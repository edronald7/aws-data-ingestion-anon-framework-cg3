"""UI web local (`cg3 ui`): servidor HTTP en 127.0.0.1, sin dependencias, mismas funciones que el CLI.

Sirve los archivos estáticos de `web/` y una API JSON (docs/12). Seguridad: solo escucha en localhost, rechaza
otro `Host`, las peticiones de la API exigen un token aleatorio (embebido en la página al abrirla) y las rutas que
tocan AWS exigen sesión activa y proyecto instalado.
"""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
from urllib.parse import unquote, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from cg3 import aws, uiapi, uiconn
from cg3 import settings as cfgmod
from cg3.buckets import substitute_vars
from cg3.config import schema_errors, semantic_checks
from cg3.plan import build_plan

def _parse(text: str, names):
    cfg = yaml.safe_load(substitute_vars(text, names.project, names.env))
    if not isinstance(cfg, dict):
        raise ValueError("el YAML debe ser un objeto")
    errs = schema_errors(cfg)
    warns: list[str] = []
    if not errs:
        errs, warns = semantic_checks(cfg)
    return cfg, errs, warns


WEB = Path(__file__).resolve().parent / "web"
MAX_BODY = 6_000_000                                          # una muestra de 3 MB viaja en base64 (~4 MB)
_TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml",
          ".png": "image/png", ".ico": "image/x-icon"}
_TEXT = {"text/html", "text/css", "text/javascript", "image/svg+xml"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
_SESSION_CODES = {"sso_caducado", "credenciales_caducadas", "credenciales_invalidas", "sin_credenciales"}


def make_handler(token: str, profile: str | None, region: str | None, project: str | None = None,
                 settings_file: str | None = None, mode: str = "ingesta"):
    """`mode`: 'ingesta' (cg3 ui) o 'anon' (cg3 ui anon). En cada modo solo existen sus rutas y la puerta comprueba SU instalación."""
    if mode not in ("ingesta", "anon"):
        raise ValueError("modo desconocido")
    lock = threading.Lock()
    conn: dict = {}              # conexión vigente (un solo usuario local): perfil, región, ambiente, sesión de boto3, estado

    def gate(env: str | None = None) -> dict | None:
        """Puerta obligatoria: sesión activa y proyecto instalado. None si se puede continuar. Si el pedido declara su ambiente
        (`env`), debe ser el de la conexión vigente: otra pestaña pudo reconectar a otro ambiente y el diálogo que vio la persona
        ya no sería el de lo que se ejecuta."""
        with lock:
            c = dict(conn)
        if not c:
            return {"error": "Conéctese primero: elija perfil, región y ambiente.", "code": "no_conectado"}
        if env is not None and env != c.get("env"):
            return {"error": f"La conexión vigente es al ambiente «{c.get('env')}» y esta pantalla trabaja con «{env}»: se reconectó desde otra "
                             "pestaña. Vuelva a conectar.", "code": "ambiente_cambiado"}
        if not c["session_ok"]:
            return {"error": "La sesión de AWS caducó. Vuelva a conectarse.", "code": "sesion_caducada"}
        if not c["installed"]:
            return {"error": ("La anonimización no está instalada en este ambiente." if mode == "anon"
                              else "El proyecto no está instalado en este ambiente."), "code": "no_instalado"}
        return None

    def guarded(fn):
        """Ejecuta una llamada a AWS; si la sesión caducó, cierra la puerta y lo informa con un código estable."""
        try:
            return fn()
        except Exception as e:                                      # noqa: BLE001
            if not type(e).__module__.startswith("botocore"):
                raise
            err = uiconn.classify(e, conn.get("profile", ""))
            if err.code in _SESSION_CODES:
                with lock:
                    if conn:
                        conn["session_ok"] = False
                return {"error": err.title, "code": "sesion_caducada", "problem": err.as_dict()}
            raise

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # silencio
            pass

        def _send(self, code: int, body: bytes, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype in _TEXT or ctype == "application/json" else ""))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            host = self.headers.get("Host", "")
            name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
            return name in ("127.0.0.1", "localhost", "[::1]")

        def _static(self) -> None:
            rel = unquote(urlsplit(self.path).path).lstrip("/") or "index.html"
            parts = rel.split("/")
            try:
                target = (WEB / rel).resolve()
                ok = (not any(p.startswith(".") or p == "" for p in parts) and target.suffix in _TYPES and target.is_file()
                      and WEB.resolve() in target.parents)
            except (ValueError, OSError):                      # p. ej. un byte nulo en la ruta
                ok = False
            if not ok:
                return self._send(404, b"{}")
            body = target.read_bytes()
            if rel == "index.html":
                body = body.replace(b"__TOKEN__", token.encode())
            self._send(200, body, _TYPES[target.suffix])

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, b"{}")
            self._static()

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0:                                          # ni se lee: un -1 haría rfile.read(-1) hasta cerrar la conexión
                self.close_connection = True
                return self._send(400, json.dumps({"error": "Content-Length inválido"}).encode())
            if n > MAX_BODY:                                   # no se lee: se rechaza para no truncar el JSON en silencio
                self.close_connection = True
                return self._send(413, json.dumps({"error": "La petición es demasiado grande (la muestra admite hasta 3 MB)."}).encode())
            raw = self.rfile.read(n) if n else b""            # siempre se consume el cuerpo, también al rechazar
            if not self._host_ok() or self.headers.get("X-CG3-Token") != token:
                return self._send(403, json.dumps({"error": "token inválido"}).encode())
            try:
                req = json.loads(raw or b"{}")
                out = self.route(self.path, req)
            except Exception as e:
                out = {"error": f"{type(e).__name__}: {e}"}
            self._send(200, json.dumps(out, ensure_ascii=False, default=str).encode())

        # ---------------------------------------------------------------- conexión
        def r_profiles(self) -> dict:
            st = cfgmod.load(settings_file)
            profiles = uiconn.list_profiles()
            chosen = uiconn.default_profile(profiles, profile or st.profile)
            by_name = {p["name"]: p for p in profiles}
            return {"profiles": profiles, "default_profile": chosen,
                    "default_region": region or st.region or by_name.get(chosen, {}).get("region") or "",
                    "regions": uiconn.DEFAULT_REGIONS, "envs": sorted({"dev", "prd", *st.env_buckets}),
                    "project": (project or os.environ.get("CG3_PROJECT") or st.project or ""),
                    "settings_path": str(st.path) if st.path else ""}

        def r_connect(self, req: dict) -> dict:
            env = req.get("env") or "dev"
            prof, reg = req.get("profile") or "", req.get("region") or ""
            st = cfgmod.load(settings_file)
            cfgmod.names_for(env, project=project, config=settings_file, settings=st)            # valida el ambiente
            out = {"ok": False, "stage": "proyecto", "problem": None, "session": None, "install": None,
                   "project": "", "env": env, "profile": prof, "region": reg}
            with lock:
                conn.clear()                                       # una conexión fallida cierra la puerta
            try:
                names = cfgmod.names_for(env, project=project, config=settings_file, settings=st, required=True)
            except cfgmod.SettingsError:
                out["problem"] = uiconn.ConnError(
                    "sin_proyecto", "El proyecto no está definido",
                    "Cree cg3.toml con `project` (cópielo de cg3.toml.example) o ejecute `cg3 ui --project <nombre>`.").as_dict()
                return out
            out["project"] = names.project
            out["stage"] = "sesion"
            try:
                uiconn.validate_inputs(prof, reg, uiconn.list_profiles())
                sess, ident = uiconn.open_session(prof, reg)
            except uiconn.ConnError as e:
                out["problem"] = e.as_dict()
                return out
            out["session"] = {**ident, "profile": prof, "region": reg}
            out["stage"] = "instalacion"
            try:
                inst = (uiconn.check_anon_install(names, sess, ident["account"]) if mode == "anon"
                        else uiconn.check_install(names, sess, ident["account"], st.path))
            except uiconn.ConnError as e:
                out["problem"] = e.as_dict()
                return out
            inst["hints"] = uiconn.install_hint_anon(env) if mode == "anon" else uiconn.install_hint(env)
            out["install"] = inst
            if not inst["installed"]:
                what = "La anonimización del proyecto" if mode == "anon" else "El proyecto"
                out["problem"] = uiconn.ConnError(
                    "no_instalado", f"{what} «{names.project}» no está instalado en «{env}»" + (" (instalación parcial)" if inst["partial"] else ""),
                    "Instálelo antes de continuar.").as_dict()
                return out
            with lock:
                conn.update({"profile": prof, "region": reg, "env": env, "account": ident["account"], "arn": ident["arn"], "project": names.project,
                             "sess": sess, "session_ok": True, "installed": True})
            out.update({"ok": True, "stage": "listo"})
            return out

        def r_status(self) -> dict:
            with lock:
                c = dict(conn)
            if not c:
                return {"connected": False, "code": "no_conectado"}
            try:
                uiconn.check_session(c["sess"], c["profile"])
            except uiconn.ConnError as e:
                with lock:
                    conn["session_ok"] = False
                return {"connected": True, "session_ok": False, "problem": e.as_dict(), "env": c["env"], "profile": c["profile"]}
            with lock:
                conn["session_ok"] = True
            return {"connected": True, "session_ok": True, "env": c["env"], "profile": c["profile"],
                    "account": c["account"], "arn": c["arn"], "region": c["region"], "project": c["project"]}

        # ---------------------------------------------------------------- rutas de la anonimización
        def route_anon(self, sub: str, req: dict, names, env: str) -> dict:
            from cg3 import uianon
            text = req.get("yaml", "")
            # --- locales: no tocan AWS (y la vista previa jamás lee datos reales salvo la muestra que el usuario sube)
            if sub == "parse":
                return uianon.parse_yaml(text, names)
            if sub == "validate":
                return uianon.validate(text, names)
            if sub == "dump":
                if not isinstance(req.get("config"), dict):
                    raise ValueError("falta la config")
                return {"yaml": uiapi.obj_to_yaml(req["config"])}
            if sub == "suggest":
                return uianon.suggest_columns(req.get("columns"))
            if sub == "from-sample":
                return uianon.columns_from_sample(req)
            if sub == "preview":
                return uianon.preview(text, names, req)
            if sub == "templates":
                return uianon.templates()
            if sub == "try-normalizers":
                return uianon.try_normalizers(req)
            if sub == "plan":
                return uianon.plan(text, names)
            if sub == "deploy" and req.get("confirm") is not True:                         # simulación: no escribe nada
                return uianon.deploy(None, names, text, req, profile, region)
            # --- con AWS: sesión activa y anonimización instalada
            blocked = gate(req.get("env") or "")                                    # el modo anon siempre declara su ambiente
            if blocked:
                return blocked
            names = cfgmod.names_for(conn["env"], project=project, config=settings_file, required=True)
            sess = conn["sess"]
            s3 = lambda: sess.client("s3")                                          # noqa: E731
            if sub == "list":
                return guarded(lambda: uianon.list_anon(s3(), names))
            if sub == "load":
                return guarded(lambda: uianon.load(s3(), names, req.get("nombre", "")))
            if sub == "ingestas":
                return guarded(lambda: uiapi.list_ingestas(s3(), names))
            if sub == "from-ingesta":
                return guarded(lambda: uianon.from_ingesta(s3(), names, req.get("tabla", "")))
            if sub == "from-catalog":
                return guarded(lambda: uianon.from_catalog(sess.client("glue"), str(req.get("database", "")), str(req.get("table", ""))))
            if sub == "diff":
                return guarded(lambda: uianon.diff(s3(), names, text, req.get("nombre", "")))
            if sub == "deploy":
                return guarded(lambda: uianon.deploy(sess, names, text, req, conn["profile"] or None, conn["region"]))
            if sub == "run":
                return guarded(lambda: uianon.run(names, sess, req))
            if sub == "status":
                return guarded(lambda: uianon.status(s3(), names, sess, req.get("nombre") or None, bool(req.get("check")), int(req.get("runs") or 0)))
            if sub == "history":
                return guarded(lambda: uianon.history(s3(), names, req.get("nombre", ""), int(req.get("limit") or 20)))
            if sub == "rollback":
                return guarded(lambda: uianon.rollback(s3(), names, req.get("nombre", ""), req.get("version", ""), req.get("confirm") is True))
            if sub == "keys/status":
                return guarded(lambda: uianon.keys_status(sess, s3(), names))
            if sub in ("keys/init", "keys/rotate"):
                return guarded(lambda: uianon.keys_create(sess, names, req, rotate=sub == "keys/rotate"))
            return {"error": "ruta desconocida"}

        # ---------------------------------------------------------------- rutas
        def route(self, path: str, req: dict) -> dict:
            if path == "/api/profiles":
                return self.r_profiles()
            if path == "/api/connect":
                return self.r_connect(req)
            if path == "/api/status":
                return self.r_status()
            if path == "/api/mode":
                return {"mode": mode}
            if mode == "anon" and not path.startswith("/api/anon/"):
                return {"error": "Esta es la UI de anonimización (`cg3 ui anon`): esa ruta es de la ingesta (`cg3 ui`).", "code": "modo"}
            if mode == "ingesta" and path.startswith("/api/anon/"):
                return {"error": "Esta ruta es de la UI de anonimización: use `cg3 ui anon`.", "code": "modo"}
            env = req.get("env") or "dev"
            names = cfgmod.names_for(env, project=project, config=settings_file)       # valida proyecto y ambiente
            if mode == "anon":
                return self.route_anon(path[len("/api/anon/"):], req, names, env)
            if path == "/api/wizard/options":
                return uiapi.wizard_options(names)
            if path == "/api/cron/check":
                return uiapi.cron_check(req.get("cron", ""))
            if path == "/api/pattern/check":
                return uiapi.pattern_check(req.get("pattern", ""), req.get("filename", ""))
            if path == "/api/layout/check":
                return uiapi.layout_check(req.get("layout", ""), req.get("example", ""), req.get("partitions"))
            if path == "/api/sample/infer":
                return uiapi.sample_infer(req)
            if path == "/api/sample/validate":
                return uiapi.sample_validate(req)
            if path == "/api/yaml/parse":
                cfg, notes = uiapi.yaml_to_obj(req.get("yaml", ""), names)
                return {"config": cfg, "notes": notes}
            if path == "/api/yaml/dump":
                if not isinstance(req.get("config"), dict):
                    raise ValueError("falta la config")
                return {"yaml": uiapi.obj_to_yaml(req["config"])}
            if path == "/api/ingestas":
                blocked = gate(req.get("env"))
                if blocked:
                    return blocked
                names = cfgmod.names_for(conn["env"], project=project, config=settings_file, required=True)
                return guarded(lambda: uiapi.list_ingestas(conn["sess"].client("s3"), names))
            if path == "/api/load":
                blocked = gate(req.get("env"))
                if blocked:
                    return blocked
                env = conn["env"]
                names = cfgmod.names_for(env, project=project, config=settings_file, required=True)
                tabla = req["tabla"]

                def _load():
                    from botocore.exceptions import ClientError
                    key = aws.config_key(tabla)
                    try:
                        body = conn["sess"].client("s3").get_object(Bucket=names.bucket("artifacts"), Key=key)["Body"].read().decode("utf-8")
                    except ClientError as e:
                        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                            return {"error": f"No hay una config desplegada para la tabla «{tabla}» en «{env}».", "code": "no_existe"}
                        raise
                    cfg, notes = uiapi.yaml_to_obj(body, names)
                    return {"yaml": body, "config": cfg, "notes": notes, "text": f"cargada s3://{names.bucket('artifacts')}/{key}"}
                return guarded(_load)
            cfg, errs, warns = _parse(req.get("yaml", ""), names)
            if path == "/api/validate":
                return {"errors": errs, "warnings": warns, "text": "" if errs else "config válida"}
            if errs:
                return {"errors": errs, "warnings": warns}
            if path == "/api/plan":
                return {"errors": [], "warnings": warns, "text": build_plan(cfg, names)}
            if path == "/api/deploy":
                real = bool(req.get("confirm"))
                d_profile, d_region = profile, region
                if real:
                    blocked = gate(req.get("env"))
                    if blocked:
                        return blocked
                    env, d_profile, d_region = conn["env"], conn["profile"] or None, conn["region"]
                names = cfgmod.names_for(env, project=project, config=settings_file, required=True)
                with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
                    f.write(req["yaml"])                     # se sube el texto original (con ${env})
                try:
                    res = guarded(lambda: aws.deploy_config(Path(f.name), cfg, names, profile=d_profile, region=d_region, dry_run=not real))
                finally:
                    Path(f.name).unlink(missing_ok=True)
                if "error" in res:
                    return res
                msg = f"{'Desplegado' if real else 'Simulación'}: s3://{res['bucket']}/{res['key']}"
                if res.get("version_id"):
                    msg += f" (versión {res['version_id']})"
                return {"errors": [], "warnings": warns, "text": msg + ("\n\n" + res["ddl"] if res.get("ddl") and not real else "")}
            return {"error": "ruta desconocida"}
    return H


def serve(host: str = "127.0.0.1", port: int = 8765, profile: str | None = None, region: str | None = None,
          open_browser: bool = True, project: str | None = None, settings_file: str | None = None, mode: str = "ingesta"):
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("la UI solo puede escuchar en localhost")
    token = secrets.token_urlsafe(16)
    srv = ThreadingHTTPServer((host, port), make_handler(token, profile, region, project, settings_file, mode))
    url = f"http://{host}:{srv.server_address[1]}/"
    print(f"cg3 ui{' anon' if mode == 'anon' else ''} en {url}  (Ctrl+C para salir)")
    if mode == "anon":
        print("UI de anonimización lista (vistas y API /api/anon/*; docs/12 §10).")
    if open_browser:
        import webbrowser
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return token
