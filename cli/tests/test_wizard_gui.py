"""Prueba de la ventana del asistente (flujo de 5 pasos). Se omite si no hay pantalla (CI sin display) o Tkinter."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    import tkinter as tk
    from cg3 import wizard
except ImportError:  # pragma: no cover
    raise unittest.SkipTest("tkinter no disponible")

sys.path.insert(0, str(Path(__file__).resolve().parent))      # permite importar test_wizard_core aunque se ejecute como módulo
from test_wizard_core import FakeCfn, FakeGlue, FakeS3, clients
import test_wizard_anon as TA
from cg3 import wizard_anon as wa
from cg3 import wizard_core as core

ROOT = Path(__file__).resolve().parents[2]


def pump(win, cond, timeout=5.0):
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        win.update()
        time.sleep(0.01)
    win.update()
    return cond()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.toml = Path(self.tmp.name) / "cg3.toml"
        self.clients = clients()
        self.factory = lambda p, r: (object(), self.clients)
        self.w = None

    def make(self, factory=None):
        try:
            self.w = wizard.Wizard(repo=ROOT, toml_path=self.toml, session_factory=factory or self.factory)
        except tk.TclError:
            self.skipTest("sin pantalla para Tk")
        self.w.withdraw()
        self.w.v_profile.set("default")
        self.w.v_region.set("us-east-1")
        return self.w

    def tearDown(self):
        try:
            if self.w:
                self.w.destroy()
        finally:
            self.tmp.cleanup()

    def connect(self):
        w = self.w
        w.connect()
        self.assertTrue(pump(w, lambda: w.identity is not None and not w.busy))

    def to_project(self):
        self.connect()
        self.w.next()
        self.assertEqual(self.w.page, wizard.P_PROJ)

    def fill_project(self, **kw):
        w = self.w
        w.v_project.set(kw.get("project", "acme-lake"))
        w.v_env.set(kw.get("env", "dev"))
        w.v_email.set(kw.get("email", ""))
        w.update()

    def next_state(self):
        return str(self.w.btn_next["state"])


class ConnectionStepTest(Base):
    def test_cannot_leave_the_connection_step_without_a_valid_session(self):
        w = self.make()
        self.assertEqual((w.page, self.next_state(), str(w.btn_prev["state"])), (wizard.P_CONN, "disabled", "disabled"))
        w.next()
        self.assertEqual(w.page, wizard.P_CONN)

    def test_connect_shows_identity_and_permissions_then_unlocks_next(self):
        w = self.make()
        self.connect()
        self.assertIn("111111111111", w.lbl_identity["text"])
        self.assertIn("✔ Permisos", w.lbl_perm["text"])
        self.assertEqual(self.next_state(), "normal")
        self.assertIn("111111111111", w.lbl_head_right["text"])
        w.next()
        self.assertEqual(w.page, wizard.P_PROJ)

    def test_denied_permissions_block_next_until_forced(self):
        self.clients.iam.denied = {"iam:CreateRole"}
        w = self.make()
        self.connect()
        self.assertEqual(w.perm["state"], "denied")
        self.assertIn("iam:CreateRole", w.lbl_perm["text"])
        self.assertEqual(self.next_state(), "disabled")
        w.v_force.set(True)
        self.assertEqual(self.next_state(), "normal")

    def test_connection_error_is_shown_inline_with_a_command_and_blocks_next(self):
        from botocore.exceptions import NoCredentialsError

        def boom(p, r):
            raise NoCredentialsError()
        w = self.make(boom)
        w.connect()
        self.assertTrue(pump(w, lambda: not w.busy and "✘" in w.lbl_identity["text"]))
        self.assertIsNone(w.identity)
        self.assertIn("no tiene credenciales", w.lbl_identity["text"])
        self.assertIn("aws configure", w.lbl_err_cmd["text"])
        self.assertEqual(self.next_state(), "disabled")
        self.assertEqual(w.page, wizard.P_CONN)

    def test_invalid_region_is_rejected_before_calling_aws(self):
        w = self.make(mock.Mock(side_effect=AssertionError("no debe llamarse")))
        w.v_region.set("Mal Region")
        w.connect()
        self.assertIn("no es válida", w.lbl_identity["text"])
        self.assertIsNone(w.identity)

    def test_changing_profile_or_region_invalidates_the_connection(self):
        w = self.make()
        self.connect()
        w.v_region.set("eu-west-1")
        w.update()
        self.assertIsNone(w.identity)
        self.assertEqual(self.next_state(), "disabled")
        self.assertIn("Aún sin verificar", w.lbl_identity["text"])

    def test_mode_choice_changes_the_steps(self):
        w = self.make()
        self.connect()
        self.assertEqual(wizard.STEPS[w.v_mode.get()][3], "Instalación")
        w.v_mode.set("uninstall")
        self.assertEqual(wizard.STEPS[w.v_mode.get()][3], "Desinstalación")


class ProjectStepTest(Base):
    def test_invalid_fields_show_inline_errors_and_block_next(self):
        w = self.make()
        self.to_project()
        self.assertEqual(self.next_state(), "disabled")                 # proyecto vacío
        self.fill_project(project="Mal Nombre", email="x")
        self.assertIn("✘", w.err_lbl["project"]["text"])
        self.assertIn("✘", w.err_lbl["email"]["text"])
        self.assertEqual(self.next_state(), "disabled")
        w.v_cycle.set("0")
        w.update()
        self.assertIn("✘", w.err_lbl["cycle"]["text"])
        self.assertIn("Complete", w.preview.get("1.0", "end"))

    def test_preview_follows_project_and_env_and_next_unlocks(self):
        w = self.make()
        self.to_project()
        self.fill_project(project="acme-lake", env="prd")
        text = w.preview.get("1.0", "end")
        self.assertIn("acme-lake-input-prd", text)
        self.assertIn("cg3-planner-acme-lake-prd", text)
        self.assertEqual(self.next_state(), "normal")
        w.prev()
        self.assertEqual(w.page, wizard.P_CONN)
        self.assertIsNotNone(w.identity)                                # volver no pierde la conexión

    def test_the_resources_box_is_tall_and_has_a_working_scrollbar(self):
        w = self.make()
        w.deiconify()
        w.update()
        self.to_project()
        self.fill_project()
        w.v_comp_anon.set(True)
        w.v_layer_staging.set(True)
        w.geometry("980x700")
        for _ in range(10):
            w.update()
        self.assertGreaterEqual(int(w.preview["height"]), 10)                  # el doble de las 5 líneas de antes
        self.assertGreaterEqual(w.preview.winfo_height(), 150)                 # y se ven de verdad en una ventana baja (antes: 73 px)
        self.assertTrue(w.preview_scroll.winfo_ismapped())                     # la barra está siempre a la vista
        self.assertGreaterEqual(w.preview_scroll.winfo_width(), 14)
        first, last = w.preview_scroll.get()
        self.assertEqual(first, 0.0)
        self.assertLess(last, 1.0)                                             # hay más líneas abajo y la barra lo indica
        w.preview.yview_moveto(1.0)
        w.update()
        self.assertAlmostEqual(w.preview_scroll.get()[1], 1.0)                 # texto y barra van enlazados
        self.assertIn("anon-master", w.preview.get("1.0", "end"))

    def _clipped(self, size):
        """Etiquetas, campos, botones y casillas del paso 2 que no se ven enteros con la ventana en `size`."""
        w = self.w
        w.geometry(size)
        for _ in range(20):
            w.update()
        page = w.pages[wizard.P_PROJ]
        bottom, right = page.winfo_rooty() + page.winfo_height(), page.winfo_rootx() + page.winfo_width()
        found, pending = [], [page]
        while pending:
            x = pending.pop()
            pending += x.winfo_children()
            if x.winfo_class() not in ("TLabel", "TEntry", "TCombobox", "TButton", "TCheckbutton") or not x.winfo_ismapped():
                continue
            if (x.winfo_rooty() + x.winfo_height() > bottom or x.winfo_rootx() + x.winfo_width() > right
                    or x.winfo_reqwidth() - x.winfo_width() > 1 or x.winfo_reqheight() - x.winfo_height() > 1):
                found.append((x.winfo_class(), str(x.cget("text"))[:40] if "text" in x.keys() else ""))
        return found

    def test_the_project_step_fits_low_windows_with_nothing_cut(self):
        w = self.make()
        w.deiconify()
        w.update()
        self.to_project()
        self.fill_project()
        w.v_comp_anon.set(True)
        w.v_layer_staging.set(True)
        for size in ("880x680", "980x700"):                                    # la ventana mínima y la de una pantalla baja
            self.assertEqual(self._clipped(size), [], size)
            self.assertGreaterEqual(w.preview.winfo_height(), 120, size)
        self.toml.write_text("esto no es = [toml")                             # el motivo que bloquea «Siguiente» tiene que verse
        w.v_toml.set(str(self.toml) + " ")
        self.assertEqual(self._clipped("880x680"), [])
        self.assertIn("inválido", w.lbl_toml["text"])
        self.assertNotIn(self.tmp.name, w.lbl_toml["text"])                    # sin la ruta completa: está en el campo

    def test_checkboxes_show_a_check_mark_instead_of_a_cross(self):
        w = self.make()
        self.assertIn("Cg3.Check.indicator", str(wizard.ttk.Style(w).layout("Card.TCheckbutton")))
        on, off = w.check_images["on"], w.check_images["off"]
        size = on.width() - 8
        top = (on.height() - size) // 2
        corner = (int(size * 0.22), top + int(size * 0.22))                    # una ✕ pasaría por aquí; el ✔ no
        vertex = (int(size * 0.42), top + int(size * 0.70))                    # vértice del ✔
        self.assertEqual(on.get(*vertex), (255, 255, 255))
        self.assertNotEqual(on.get(*corner), (255, 255, 255))
        self.assertEqual(off.get(*vertex), (255, 255, 255))                    # vacía: todo el interior es blanco
        self.assertEqual(off.get(*corner), (255, 255, 255))
        self.assertTrue(on.transparency_get(on.width() - 1, on.height() // 2))  # margen transparente antes del texto

    def test_toml_status_messages(self):
        w = self.make()
        self.to_project()
        self.fill_project()
        self.assertIn("aún no existe", w.lbl_toml["text"])
        self.toml.write_text('project = "acme-lake"\nregion = "us-east-1"\n')
        w.v_toml.set(str(self.toml))
        w.update()
        self.assertIn("coincide", w.lbl_toml["text"])
        w.v_email.set("datos@acme.example")
        w.update()
        self.assertIn("difiere", w.lbl_toml["text"])
        self.toml.write_text("esto no es = [toml")
        w.v_toml.set(str(self.toml) + " ")
        w.update()
        self.assertIn("inválido", w.lbl_toml["text"])
        self.assertEqual(self.next_state(), "disabled")

    def test_loads_existing_toml_into_form(self):
        self.toml.write_text('project = "ya-existe"\nregion = "us-west-2"\nalert_email = "x@y.example"\ncycle_minutes = 30\n')
        w = self.make()
        w.v_toml.set(str(self.toml))
        w._load_existing_toml()
        self.assertEqual((w.v_project.get(), w.v_region.get(), w.v_email.get(), w.v_cycle.get()),
                         ("ya-existe", "us-west-2", "x@y.example", "30"))


class InstallFlowTest(Base):
    def setUp(self):
        super().setUp()
        self.clients.s3, self.clients.cfn, self.clients.glue = FakeS3(), FakeCfn(None), FakeGlue()
        self.installed_with = {}

        def fake_install(names, sess, repo, **kw):
            kw["progress"]("Creando recursos…")
            self.installed_with = dict(kw, names=names)
            full = clients()
            self.clients.s3, self.clients.cfn, self.clients.glue = full.s3, full.cfn, full.glue
            return {}
        p = mock.patch.object(core, "install", side_effect=fake_install)
        p.start()
        self.addCleanup(p.stop)

    def to_review(self, **kw):
        self.to_project()
        self.fill_project(**kw)
        self.w.next()
        self.assertEqual(self.w.page, wizard.P_REVIEW)
        self.assertTrue(pump(self.w, lambda: self.w.summary is not None))

    def test_full_install_flow(self):
        w = self.make()
        self.to_review(email="datos@acme.example")
        self.assertEqual(self.next_state(), "disabled")                 # falta confirmar la cuenta
        self.assertIn("No hay nada instalado", w.lbl_state["text"])
        self.assertEqual(w.rv["project"]["text"], "acme-lake / dev")
        self.assertEqual(str(w.btn_next["text"]), "Instalar")
        w.v_confirm_account.set(True)
        self.assertEqual(self.next_state(), "normal")
        w.next()
        self.assertEqual(w.page, wizard.P_RUN)
        self.assertTrue(pump(w, lambda: w.run_ok))
        self.assertEqual(self.installed_with["alert_email"], "datos@acme.example")
        self.assertIn("Creando recursos", w.log.get("1.0", "end"))
        self.assertTrue(self.toml.exists())                             # se creó cg3.toml con los valores del formulario
        from cg3.settings import tomllib                # tomllib no existe en Python 3.10
        self.assertEqual(tomllib.loads(self.toml.read_text())["alert_email"], "datos@acme.example")
        self.assertEqual((self.next_state(), str(w.btn_prev["state"])), ("normal", "disabled"))
        w.next()
        self.assertEqual(w.page, wizard.P_DONE)
        self.assertIn("✔ Proyecto instalado", w.banner["text"])
        self.assertIn("cg3 ui", [c.cget("text") for f in w.fr_next.winfo_children() for c in f.winfo_children()
                                 if c.winfo_class() == "TLabel"])
        self.assertEqual(w.btn_next["text"], "Cerrar")

    def test_toml_is_not_written_when_unchecked_and_existing_one_is_kept(self):
        self.toml.write_text('project = "otro"\n')
        w = self.make()
        w.v_toml.set(str(self.toml))
        self.to_review()
        self.assertTrue(w.chk_toml.winfo_ismapped() or w.chk_toml.grid_info())      # difiere: se ofrece actualizarlo
        w.v_write_toml.set(False)
        w.v_confirm_account.set(True)
        w.next()
        self.assertTrue(pump(w, lambda: w.run_ok))
        self.assertEqual(self.toml.read_text(), 'project = "otro"\n')

    def test_back_from_review_keeps_data_and_install_failure_allows_retry(self):
        w = self.make()
        self.to_review()
        w.prev()
        self.assertEqual((w.page, w.v_project.get()), (wizard.P_PROJ, "acme-lake"))
        w.next()
        pump(w, lambda: w.summary is not None)
        w.v_confirm_account.set(True)
        with mock.patch.object(core, "install", side_effect=RuntimeError("fallo simulado")):
            w.next()
            self.assertTrue(pump(w, lambda: bool(w.lbl_run_err["text"])))
        self.assertIn("fallo simulado", w.lbl_run_err["text"])
        self.assertFalse(w.run_ok)
        self.assertEqual((self.next_state(), str(w.btn_prev["state"])), ("disabled", "normal"))
        self.assertTrue(w.btn_retry.winfo_manager())
        w._run()                                                         # reintentar (ahora sí funciona)
        self.assertTrue(pump(w, lambda: w.run_ok))

    def test_already_installed_is_announced_in_the_review(self):
        self.clients.s3, self.clients.cfn, self.clients.glue = clients().s3, clients().cfn, clients().glue
        w = self.make()
        self.to_review()
        self.assertIn("ya está instalado", w.lbl_state["text"])


class UninstallFlowTest(Base):
    def test_uninstall_requires_typing_the_project_and_lists_buckets(self):
        w = self.make()
        self.to_project()
        w.v_mode.set("uninstall")
        self.fill_project()
        w.next()
        self.assertEqual(w.page, wizard.P_REVIEW)
        self.assertTrue(pump(w, lambda: w.plan is not None))
        self.assertIn("SE ELIMINARÁ", w.plan_text.get("1.0", "end"))
        self.assertIn("NO SE ELIMINARÁ", w.plan_text.get("1.0", "end"))
        self.assertEqual(str(w.btn_next["text"]), "Desinstalar")
        self.assertEqual(self.next_state(), "disabled")
        w.v_typed.set("otro")
        self.assertEqual(self.next_state(), "disabled")
        w.v_typed.set("acme-lake")
        self.assertEqual(self.next_state(), "normal")
        with mock.patch.object(core, "uninstall", return_value={"jobs_deleted": [], "stack_deleted": True, "buckets_pending": [
                {"role": "input", "name": "acme-lake-input-dev", "managed": True}]}) as un:
            self.clients.cfn = FakeCfn(None)
            w.next()
            self.assertTrue(pump(w, lambda: w.run_ok))
        un.assert_called_once()
        w.next()
        self.assertEqual(w.page, wizard.P_DONE)
        self.assertIn("acme-lake-input-dev", w.buckets_text.get("1.0", "end"))
        self.assertIn("NO se borran", w.lbl_done_sub["text"].replace("NO se borran", "NO se borran"))


class ComponentsStepTest(Base):
    def test_default_is_ingestion_only_and_the_layer_options_follow_the_anonymization_checkbox(self):
        w = self.make()
        self.to_project()
        self.assertEqual((w.v_comp_ingesta.get(), w.v_comp_anon.get()), (True, False))
        self.assertFalse(w.fr_layers.winfo_manager())                                  # sin anonimización no hay capas que elegir
        self.fill_project()
        w.v_comp_anon.set(True)
        w.update()
        self.assertTrue(w.fr_layers.winfo_manager())
        self.assertEqual(w.components(), wa.Components(ingesta=True, anon=True, layers=("landing",), create_key=True))
        w.v_layer_staging.set(True)
        self.assertEqual(w.components().layers, ("landing", "staging"))
        w.v_comp_anon.set(False)
        w.update()
        self.assertFalse(w.fr_layers.winfo_manager())

    def test_the_preview_lists_only_what_the_selection_creates(self):
        w = self.make()
        self.to_project()
        self.fill_project()
        text = lambda: w.preview.get("1.0", "end")                                     # noqa: E731
        self.assertIn("acme-lake-landing-dev", text())
        self.assertNotIn("anon", text())
        self.assertNotIn("staging", text())
        w.v_comp_anon.set(True)
        w.v_layer_staging.set(True)
        t = text()
        for s in ("acme-lake-staging-dev", "acme-lake-analytics-dev", "cg3-anon-acme-lake-dev", "cg3-anon-trigger-acme-lake-dev",
                  "cg3/acme-lake/dev/anon-master/<n>"):
            self.assertIn(s, t)
        w.v_comp_ingesta.set(False)
        w.v_layer_landing.set(False)
        t = text()
        self.assertNotIn("acme-lake-input-dev", t)                                     # solo anonimización desde staging: sin input ni landing
        self.assertNotIn("cg3-planner", t)

    def test_invalid_selections_block_next_with_an_inline_message(self):
        w = self.make()
        self.to_project()
        self.fill_project()
        w.v_comp_ingesta.set(False)
        w.update()
        self.assertIn("al menos un componente", w.err_lbl["components"]["text"])
        self.assertEqual(self.next_state(), "disabled")
        w.v_comp_anon.set(True)
        w.v_layer_landing.set(False)
        w.update()
        self.assertIn("al menos una capa", w.err_lbl["components"]["text"])
        self.assertEqual(self.next_state(), "disabled")
        w.v_layer_staging.set(True)
        w.update()
        self.assertEqual(self.next_state(), "normal")

    def test_uninstall_mode_relabels_and_hides_install_only_options(self):
        w = self.make()
        self.to_project()
        w.v_comp_anon.set(True)
        self.assertIn("instalar", w.lbl_comp_title["text"])
        self.assertTrue(w.fr_layers.winfo_manager())
        w.v_mode.set("uninstall")
        w.update()
        self.assertIn("desinstalar", w.lbl_comp_title["text"])
        self.assertFalse(w.fr_layers.winfo_manager())
        w.v_layer_landing.set(False)                                                  # al desinstalar las capas no importan
        self.fill_project()
        self.assertEqual(self.next_state(), "normal")


class AnonInstallFlowTest(Base):
    """Instalación con la anonimización, con dobles de AWS (CloudFormation de varios stacks y Secrets Manager)."""

    def setUp(self):
        super().setUp()
        self.clients = TA.clients(anon_installed=False)
        self.factory = lambda p, r: (object(), self.clients)
        self.calls = []
        self.ps = [mock.patch.object(core, "install", side_effect=self.fake_ing),
                   mock.patch.object(wa, "install_anon", side_effect=self.fake_anon)]
        for p in self.ps:
            p.start()
            self.addCleanup(p.stop)

    def fake_ing(self, names, sess, repo, **kw):
        self.calls.append("ingesta")
        kw["progress"]("Creando recursos de la ingesta")
        return {"stack": "CREADO"}

    def fake_anon(self, names, sess, repo, **kw):
        self.calls.append(("anon", kw["layers"], kw["create_key"]))
        kw["progress"]("Creando recursos de la anonimización")
        self.clients.s3 = TA.clients(layers=("landing", "staging")).s3             # ahora sí existe todo
        self.clients.cfn = TA.clients(layers=("landing", "staging")).cfn
        self.clients.sm = TA.FakeSm((1,))
        return {"stack": "CREADO", "llave": self.key}

    key = {"estado": "creada", "version": 1, "secreto": "cg3/acme-lake/dev/anon-master/1"}

    def to_review(self, staging=True):
        w = self.w
        self.to_project()
        self.fill_project()
        w.v_comp_anon.set(True)
        w.v_layer_staging.set(staging)
        w.next()
        self.assertEqual(w.page, wizard.P_REVIEW)
        self.assertTrue(pump(w, lambda: w.summary is not None))

    def test_review_shows_the_bucket_table_with_create_or_use(self):
        w = self.make()
        self.to_review()
        rows = {w.tree_buckets.item(i, "text"): w.tree_buckets.item(i, "values") for i in w.tree_buckets.get_children()}
        self.assertEqual(list(rows), ["artifacts", "input", "landing", "staging", "analytics", "logs_qa"])
        self.assertEqual(rows["staging"][:2], ("acme-lake-staging-dev", "crear"))        # no existe: lo crea la anonimización
        self.assertEqual(rows["landing"][1], "usar")
        self.assertIn("job de anonimización", rows["analytics"][2])
        self.assertIn("Ingesta (Planner cada 15 min)", w.rv["cycle"]["text"])
        self.assertIn("landing y staging", w.rv["cycle"]["text"])
        self.assertIn("se creará la versión 1", w.lbl_state["text"])

    def test_install_runs_both_components_and_the_done_page_shows_both(self):
        w = self.make()
        self.to_review()
        w.v_confirm_account.set(True)
        w.next()
        self.assertTrue(pump(w, lambda: w.run_ok), w.lbl_run_err["text"])
        self.assertEqual(self.calls, ["ingesta", ("anon", ("landing", "staging"), True)])
        log = w.log.get("1.0", "end")
        self.assertIn("== Ingesta ==", log)
        self.assertIn("== Anonimización ==", log)
        w.next()
        self.assertEqual(w.page, wizard.P_DONE)
        chips = [c.cget("text") for f in w.fr_chips.winfo_children() for c in f.winfo_children()]
        self.assertEqual([t.split()[:3] for t in chips if "Ingesta" in t][0][:2], ["✔", "Ingesta"])         # un chip por componente cuando hay dos
        self.assertTrue(any(t.startswith("✔ Anonimización ") for t in chips), chips)
        self.assertFalse(any(t.startswith("✘") for t in chips), chips)
        cmds = " ".join(c.cget("text") for f in w.fr_next.winfo_children() for c in f.winfo_children() if c.winfo_class() == "TLabel")
        self.assertIn("cg3 anon init <nombre> --from-ingesta", cmds)
        self.assertIn("cg3 anon keys status --env dev", cmds)
        self.assertIn("cg3 ui", cmds)

    def test_a_key_that_could_not_be_created_is_shown_with_its_command(self):
        AnonInstallFlowTest.key = {"estado": "omitida", "motivo": "AccessDenied", "comando": "cg3 anon keys init --env dev --yes"}
        self.addCleanup(setattr, AnonInstallFlowTest, "key", {"estado": "creada", "version": 1, "secreto": "x"})
        w = self.make()
        self.to_review()
        w.v_confirm_account.set(True)
        w.next()
        self.assertTrue(pump(w, lambda: w.run_ok))
        w.next()
        def texts(widget):
            out = [widget.cget("text")] if "text" in widget.keys() else []
            for ch in widget.winfo_children():
                out += texts(ch)
            return out
        cmds = " ".join(texts(w.fr_next))
        self.assertIn("cg3 anon keys init --env dev --yes", cmds)
        self.assertIn("Falta la llave", cmds)

    def test_missing_landing_without_ingestion_blocks_the_install(self):
        b = wa.Names("acme-lake", "dev").buckets
        self.clients.s3 = TA.T.FakeS3({b["artifacts"], b["logs_qa"]}, set())            # no hay landing (nadie instaló la ingesta)
        w = self.make()
        self.to_project()
        self.fill_project()
        w.v_comp_ingesta.set(False)
        w.v_comp_anon.set(True)
        w.next()
        self.assertTrue(pump(w, lambda: w.summary is not None))
        w.v_confirm_account.set(True)
        self.assertIn("No existe el bucket de landing", w.lbl_state["text"])
        self.assertEqual(self.next_state(), "disabled")
        w.prev()
        w.v_layer_landing.set(False)
        w.v_layer_staging.set(True)
        w.next()
        self.assertTrue(pump(w, lambda: w.summary is not None))
        w.v_confirm_account.set(True)
        self.assertEqual(self.next_state(), "normal")

    def test_the_review_never_hides_its_confirmations_in_low_windows(self):
        # el peor caso de alto: dos componentes, cg3.toml que difiere y permisos faltantes (tres casillas y un error)
        self.clients.iam.denied = {"kms:CreateKey", "secretsmanager:CreateSecret"}
        self.toml.write_text('project = "otro"\n')
        w = self.make()
        w.deiconify()
        w.update()
        self.connect()
        w.next()
        self.fill_project()
        w.v_comp_anon.set(True)
        w.v_layer_staging.set(True)
        w.next()
        self.assertTrue(pump(w, lambda: w.summary is not None and not w.busy))
        page = w.pages[wizard.P_REVIEW]
        for size in ("880x680", "980x700"):
            w.geometry(size)
            for _ in range(20):
                w.update()
            bottom = page.winfo_rooty() + page.winfo_height()
            for widget in (w.chk_perm, w.chk_toml, w.chk_account, w.lbl_review_err, w.lbl_state):
                self.assertTrue(widget.winfo_ismapped(), (size, widget))
                self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), bottom, (size, str(widget.cget("text"))[:40]))
                self.assertGreaterEqual(widget.winfo_height(), widget.winfo_reqheight(), (size, str(widget.cget("text"))[:40]))
            self.assertGreaterEqual(w.tree_buckets.winfo_height(), 70, size)     # la tabla se encoge, pero sigue usable…
            self.assertTrue(w.tree_scroll.winfo_ismapped(), size)
            if size == "880x680":                                                # en la ventana mínima quedan filas fuera de la vista…
                self.assertLess(w.tree_scroll.get()[1], 1.0)                     # …la barra lo indica…
                w.tree_buckets.yview_moveto(1.0)
                w.update()
                self.assertAlmostEqual(w.tree_scroll.get()[1], 1.0)              # …y permite llegar a la última
        self.assertEqual(self.next_state(), "disabled")
        w.v_force_perm.set(True)
        w.v_confirm_account.set(True)
        w.update()
        self.assertEqual(self.next_state(), "normal")                           # con las casillas a la vista se puede instalar

    def test_the_review_error_takes_no_room_until_there_is_one(self):
        w = self.make()
        self.to_project()
        self.fill_project()
        w.next()
        self.assertTrue(pump(w, lambda: w.summary is not None and not w.busy))
        self.assertFalse(w.lbl_review_err.winfo_manager())
        w._review_error("✘ algo falló")
        self.assertTrue(w.lbl_review_err.winfo_manager())
        w._review_error("")
        self.assertFalse(w.lbl_review_err.winfo_manager())

    def test_missing_anonymization_permissions_need_an_explicit_override(self):
        self.clients.iam.denied = {"kms:CreateKey", "secretsmanager:CreateSecret"}
        w = self.make()
        self.connect()                                                                  # los permisos de la ingesta alcanzan: se conecta
        self.assertEqual(w.perm["state"], "ok")
        w.next()
        self.fill_project()
        w.v_comp_anon.set(True)
        w.v_layer_staging.set(True)
        w.next()
        self.assertTrue(pump(w, lambda: w.summary is not None))
        w.v_confirm_account.set(True)
        self.assertIn("kms:CreateKey", w.lbl_review_err["text"])
        self.assertEqual(self.next_state(), "disabled")
        self.assertTrue(w.chk_perm.winfo_manager())
        w.v_force_perm.set(True)
        self.assertEqual(self.next_state(), "normal")

    def test_ingestion_only_never_asks_for_the_anonymization_permissions(self):
        self.clients.iam.denied = {"kms:CreateKey"}
        w = self.make()
        self.to_project()
        self.fill_project()
        w.next()
        self.assertTrue(pump(w, lambda: w.summary is not None))
        w.v_confirm_account.set(True)
        self.assertEqual((self.next_state(), w.lbl_review_err["text"]), ("normal", ""))


class AnonUninstallFlowTest(Base):
    def setUp(self):
        super().setUp()
        self.clients = TA.clients(layers=("landing", "staging"))
        self.factory = lambda p, r: (object(), self.clients)

    def to_review(self, ingesta, anon):
        w = self.w
        self.to_project()
        w.v_mode.set("uninstall")
        self.fill_project()
        w.v_comp_ingesta.set(ingesta)
        w.v_comp_anon.set(anon)
        w.next()
        self.assertEqual(w.page, wizard.P_REVIEW)
        self.assertTrue(pump(w, lambda: w.plan is not None))

    def test_plan_names_what_goes_and_what_never_goes(self):
        w = self.make()
        self.to_review(ingesta=False, anon=True)
        t = w.plan_text.get("1.0", "end")
        self.assertIn("Anonimización:", t)
        self.assertNotIn("Ingesta:", t)
        self.assertIn(f"Stack {wa.Names('acme-lake', 'dev').anon_stack}", t)
        for s in ("NO SE ELIMINARÁ", "bucket acme-lake-analytics-dev", "secreto de llave cg3/acme-lake/dev/anon-master/1", "CMK arn:aws:kms"):
            self.assertIn(s, t)
        w.v_typed.set("acme-lake")
        self.assertEqual(self.next_state(), "normal")

    def test_only_the_selected_component_is_uninstalled_and_the_result_lists_keys_and_buckets(self):
        w = self.make()
        self.to_review(ingesta=False, anon=True)
        w.v_typed.set("acme-lake")
        with mock.patch.object(core, "uninstall") as ing:
            w.next()
            self.assertTrue(pump(w, lambda: w.run_ok), w.lbl_run_err["text"])
        ing.assert_not_called()                                                         # la ingesta no se toca
        self.assertEqual(list(w.result), ["anonimizacion"])
        self.assertEqual(self.clients.cfn.deleted, [wa.Names("acme-lake", "dev").anon_stack])
        w.next()
        self.assertEqual(w.page, wizard.P_DONE)
        text = w.buckets_text.get("1.0", "end")
        for s in ("secreto cg3/acme-lake/dev/anon-master/1", "CMK arn:aws:kms", "NO elimina datos ni llaves", "acme-lake-analytics-dev"):
            self.assertIn(s, text)
        self.assertIn("NO se borran", w.lbl_done_sub["text"])
        self.assertTrue(w.btn_buckets.winfo_manager())

    def test_both_components_uninstall_the_anonymization_first(self):
        w = self.make()
        self.to_review(ingesta=True, anon=True)
        w.v_typed.set("acme-lake")
        TA.T.EVENTS.clear()
        w.next()
        self.assertTrue(pump(w, lambda: w.run_ok), w.lbl_run_err["text"])
        stacks = [e for e in TA.T.EVENTS if e.startswith("stack:")]
        self.assertEqual(stacks, [f"stack:{wa.Names('acme-lake', 'dev').anon_stack}", f"stack:{wa.Names('acme-lake', 'dev').stack}"])
        self.assertEqual(sorted(w.result), ["anonimizacion", "ingesta"])


class LayoutTest(Base):
    def test_no_page_needs_more_room_than_the_window_gives_it(self):
        w = self.make()
        w.deiconify()
        w.update()
        self.connect()
        self.fill_project(email="datos@acme.example")
        full = clients()
        self.clients.s3, self.clients.cfn, self.clients.glue = full.s3, full.cfn, full.glue
        for page in range(5):
            if page == wizard.P_REVIEW:
                w.v_confirm_account.set(False)
            w.page = page
            w._goto(page) if page not in (wizard.P_RUN, wizard.P_DONE) else None
            if page == wizard.P_DONE:
                w.result, w.summary = {"ingesta": {"buckets_pending": []}}, {"installed": True, "partial": False}
                w._items = core.installed_status(w.compute_names(), self.clients, None, "111111111111")[0]
                w._goto(page)
            w.update()
            pump(w, lambda: not w.busy)
            room = w.pages[page].winfo_height()
            need = w.pages[page].winfo_reqheight()
            self.assertLessEqual(need, room, f"paso {page + 1}: necesita {need}px y hay {room}px")


class LayoutAllComponentsTest(Base):
    """Con la selección más cargada (ambos componentes, dos capas) ninguna página puede necesitar más espacio que la ventana."""

    def test_every_page_fits_with_both_components_and_both_layers(self):
        self.clients = TA.clients(layers=("landing", "staging"))
        self.factory = lambda p, r: (object(), self.clients)
        w = self.make()
        w.deiconify()
        w.update()
        self.connect()
        self.fill_project(email="datos@acme.example")
        w.v_comp_anon.set(True)
        w.v_layer_staging.set(True)
        w.update()
        w.v_confirm_account.set(False)
        for page in (wizard.P_PROJ, wizard.P_REVIEW):
            w._goto(page)
            pump(w, lambda: not w.busy)
            self.assertLessEqual(w.pages[page].winfo_reqheight(), w.pages[page].winfo_height(), f"paso {page + 1}")
        w.result = {"ingesta": {}, "anonimizacion": {"llave": {"estado": "creada"}}}
        comp = w.components()
        w.statuses = wa.components_status(w.compute_names(), self.clients, None, "111111111111", comp)
        w.summary, w._items = w._combine(w.statuses, comp), w._status_items(w.statuses, comp)
        w._goto(wizard.P_DONE)
        w.update()
        self.assertLessEqual(w.pages[wizard.P_DONE].winfo_reqheight(), w.pages[wizard.P_DONE].winfo_height(), "paso 5")
        w.v_mode.set("uninstall")
        w.v_typed.set("")
        w._goto(wizard.P_REVIEW)
        pump(w, lambda: w.plan is not None)
        w.update()
        self.assertLessEqual(w.pages[wizard.P_REVIEW].winfo_reqheight(), w.pages[wizard.P_REVIEW].winfo_height(), "revisión de desinstalación")


class RoundedStyleTest(Base):
    """Esquinas redondeadas del asistente (cg3/wizard_theme.py)."""

    def widgets(self, widget):
        for child in widget.winfo_children():
            yield child
            yield from self.widgets(child)

    def test_buttons_fields_card_and_panels_use_rounded_elements(self):
        w = self.make()
        st = wizard.ttk.Style(w)
        for style, element in (("TButton", "Cg3.secondary.card"), ("Primary.TButton", "Cg3.primary.card"), ("Foot.TButton", "Cg3.secondary.foot"),
                               ("FootPrimary.TButton", "Cg3.primary.foot"), ("FootDanger.TButton", "Cg3.danger.foot"),
                               ("Soft.TButton", "Cg3.secondary.soft"), ("TEntry", "Cg3.field"), ("TCombobox", "Cg3.field"),
                               ("Rounded.TFrame", "Cg3.card"), ("Panel.TFrame", "Cg3.panel"), ("Treeview", "Cg3.table")):
            self.assertEqual(st.layout(style)[0][0], element, style)
        self.assertEqual(str(w.card["style"]), "Rounded.TFrame")
        for box in (w.preview.box, w.plan_text.box, w.log.box, w.buckets_text.box, w.conn_box):
            self.assertEqual(str(box["style"]), "Panel.TFrame")

    def test_corners_show_what_is_behind_and_the_center_the_element_color(self):
        w = self.make()
        rgb = lambda c: tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))                  # noqa: E731
        for name, outside, fill in (("Cg3.primary.foot", wizard.BG, wizard.BLUE), ("Cg3.primary.card", wizard.SURF, wizard.BLUE),
                                    ("Cg3.danger.foot", wizard.BG, wizard.ERR), ("Cg3.card", wizard.BG, wizard.SURF),
                                    ("Cg3.panel", wizard.SURF, wizard.SURF2), ("Cg3.field", wizard.SURF, wizard.SURF)):
            img = w.rounded.images[name][""]
            for x, y in ((0, 0), (img.width() - 1, 0), (0, img.height() - 1), (img.width() - 1, img.height() - 1)):
                self.assertEqual(img.get(x, y), rgb(outside), (name, x, y))
            self.assertEqual(img.get(img.width() // 2, img.height() // 2), rgb(fill), name)
        self.assertEqual(w.rounded.images["Cg3.field"]["focus"].get(20, 0), rgb(wizard.CYAN))      # foco visible, como en la web

    def test_every_button_has_the_corner_color_of_what_is_behind_it(self):
        self.clients.s3, self.clients.cfn, self.clients.glue = FakeS3(), FakeCfn(None), FakeGlue()
        w = self.make()
        self.connect()
        foot = w.btn_next.master
        buttons = [x for x in self.widgets(w) if x.winfo_class() == "TButton"]
        self.assertGreaterEqual(len(buttons), 10)
        for b in buttons:
            style = str(b["style"]) or "TButton"
            if b.master is foot:
                self.assertTrue(style.startswith("Foot"), (b["text"], style))
            elif b is w.btn_err_copy:
                self.assertEqual(style, "Soft.TButton")
            else:
                self.assertFalse(style.startswith(("Foot", "Soft")), (b["text"], style))
        w.v_mode.set("uninstall")
        w.page = wizard.P_REVIEW
        w._refresh_nav()
        self.assertEqual(str(w.btn_next["style"]), "FootDanger.TButton")

    def test_the_drop_down_still_opens_from_its_arrow(self):
        w = self.make()
        w.deiconify()
        w.update()
        box = w.cb_region
        middle, height = box.winfo_width() // 2, box.winfo_height() // 2
        self.assertIn("textarea", box.identify(middle, height))
        self.assertNotIn("textarea", box.identify(box.winfo_width() - 14, height))      # ttk abre la lista fuera del área de texto

if __name__ == "__main__":
    unittest.main()
