"""Asistente de instalación y desinstalación de cg3 (GUI con Tkinter). Toda la lógica está en `cg3.wizard_core`.

Es un asistente lineal con «Anterior» y «Siguiente» (docs/10). Cinco pasos:

  1. Conexión       perfil de ~/.aws + región; verifica credenciales y permisos. Sin conexión válida no se avanza.
  2. Proyecto       proyecto, ambiente, correo de alertas, ciclo y cg3.toml, con validación mientras se escribe.
  3. Revisión       resumen + estado actual en AWS; el usuario confirma la cuenta (instalar) o escribe el proyecto (desinstalar).
  4. Instalación    (o Desinstalación) con progreso y registro.
  5. Listo          checks verdes y siguientes pasos (o la lista de buckets que hay que borrar a mano).

Los componentes (ingesta y/o anonimización) se eligen en el paso 2 y se instalan o desinstalan por separado (`cg3.wizard_anon`). Los buckets,
los secretos de llave y las CMK nunca se eliminan. Los colores y el logo son los de la UI web (`cg3 ui`).
"""
from __future__ import annotations

import queue
import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, ttk

from cg3 import aws, settings, uiconn
from cg3 import wizard_anon as wa
from cg3 import wizard_core as core
from cg3 import wizard_theme as wt
from cg3.buckets import PLACEHOLDER_ENV, PLACEHOLDER_PROJECT, Names, check_env, check_project

# Paleta de la UI web (cg3/web/css/app.css)
NAVY, BLUE, BLUE_DARK, CYAN, ORANGE = "#0a2a5e", "#0751a7", "#063d96", "#03b9ec", "#ff7900"
BG, SURF, SURF2, BORDER = "#f4f7fc", "#ffffff", "#eef3fb", "#d5e0f0"
TEXT, MUTED = "#14264a", "#55688d"
OK, OK_BG, ERR, ERR_BG, WARN, WARN_BG = "#16794a", "#e6f5ee", "#b3261e", "#fdecea", "#8a5a00", "#fff4dc"
DISABLED_BG = "#a9b8d4"
SCROLL = "#7d97c4"                  # control de la barra de desplazamiento: se distingue del fondo
PREVIEW_LINES = 10                  # alto mínimo del cuadro «Recursos que se crearán» (paso 2)
LEFT_W = 380                        # ancho de la columna izquierda del paso 2 (el resto es para componentes y recursos)

ASSETS = Path(__file__).resolve().parent / "web" / "assets"
P_CONN, P_PROJ, P_REVIEW, P_RUN, P_DONE = range(5)
STEPS = {"install": ["Conexión", "Proyecto", "Revisión", "Instalación", "Listo"],
         "uninstall": ["Conexión", "Proyecto", "Revisión", "Desinstalación", "Listo"]}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def default_toml_path() -> Path:
    found = settings.find_config()
    return found or (aws.REPO / "cg3.toml")


def _lerp(a: str, b: str, t: float) -> str:
    ca, cb = [int(a[i:i + 2], 16) for i in (1, 3, 5)], [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


class Wizard(tk.Tk):
    def __init__(self, repo: Path | None = None, session_factory=None, toml_path: Path | None = None):
        super().__init__()
        self.title("cg3 — Asistente de instalación")
        self.geometry(f"980x{min(800, max(680, self.winfo_screenheight() - 100))}")      # más alto si la pantalla lo permite (hay más que mostrar)
        self.minsize(880, 680)
        self.configure(bg=BG)
        self.repo = repo or aws.REPO
        self.toml_path = toml_path or default_toml_path()
        self._session_factory = session_factory or self._default_session
        self._q: queue.Queue = queue.Queue()
        self.sess = None
        self.clients: core.Clients | None = None
        self.identity: dict | None = None
        self.perm: dict | None = None
        self.summary: dict | None = None
        self.plan: dict | None = None
        self.result: dict | None = None
        self.busy = False
        self.page = P_CONN
        self.run_ok = False
        self._conn_key: tuple[str, str] | None = None
        self._quiet = False                 # evita invalidar la conexión al completar la región automáticamente
        self._wrap: list[ttk.Label] = []
        self._images: list[tk.PhotoImage] = []
        self.log_lines: list[str] = []
        self._project_errs: dict[str, str] = {"project": "pendiente"}
        self._items: list = []
        self._has_conn_error = False

        try:
            self.profiles = uiconn.list_profiles()
        except Exception:                   # botocore ausente o ~/.aws ilegible: se puede escribir el perfil a mano
            self.profiles = []
        self.v_profile = tk.StringVar(value="")
        self.v_region = tk.StringVar(value="")
        self.v_project = tk.StringVar()
        self.v_env = tk.StringVar(value="dev")
        self.v_email = tk.StringVar()
        self.v_cycle = tk.StringVar(value="15")
        self.v_toml = tk.StringVar(value=str(self.toml_path))
        self.v_mode = tk.StringVar(value="install")
        self.v_force = tk.BooleanVar(value=False)
        self.v_confirm_account = tk.BooleanVar(value=False)
        self.v_write_toml = tk.BooleanVar(value=True)
        self.v_typed = tk.StringVar()
        self.v_comp_ingesta = tk.BooleanVar(value=True)
        self.v_comp_anon = tk.BooleanVar(value=False)
        self.v_layer_landing = tk.BooleanVar(value=True)
        self.v_layer_staging = tk.BooleanVar(value=False)
        self.v_create_key = tk.BooleanVar(value=True)
        self.v_force_perm = tk.BooleanVar(value=False)
        self.statuses: dict = {}                       # estado por componente tras consultar/ejecutar
        self.plans: dict = {}                          # plan de desinstalación por componente
        self.problems: list[str] = []                  # motivos por los que la selección no se puede instalar
        self.anon_perm: dict | None = None
        self.v_profile.set(uiconn.default_profile(self.profiles) or "default")
        self._fill_region_from_profile()
        self._load_existing_toml()

        self._style()
        self._build()
        for v in (self.v_profile, self.v_region):
            v.trace_add("write", lambda *a: self._conn_inputs_changed())
        for v in (self.v_project, self.v_env, self.v_email, self.v_cycle, self.v_toml):
            v.trace_add("write", lambda *a: self._project_changed())
        for v in (self.v_comp_ingesta, self.v_comp_anon, self.v_layer_landing, self.v_layer_staging, self.v_create_key):
            v.trace_add("write", lambda *a: self._project_changed())
        for v in (self.v_force, self.v_force_perm, self.v_confirm_account, self.v_typed, self.v_mode):
            v.trace_add("write", lambda *a: self._refresh_nav())
        self.v_mode.trace_add("write", lambda *a: self._draw_stepper())
        self.v_mode.trace_add("write", lambda *a: self._project_changed())
        self.bind("<Return>", self._on_return)
        self.protocol("WM_DELETE_WINDOW", self._quit)
        self._project_changed()
        self._goto(P_CONN)
        self._poll_id = self.after(100, self._poll)

    def destroy(self) -> None:
        try:
            self.after_cancel(self._poll_id)
        except (AttributeError, tk.TclError):
            pass
        super().destroy()

    # ------------------------------------------------------------------ estilo
    def _style(self) -> None:
        base = tkfont.nametofont("TkDefaultFont")
        fam = base.actual("family")
        self.f_base = tkfont.Font(family=fam, size=12)
        self.f_small = tkfont.Font(family=fam, size=11)
        self.f_bold = tkfont.Font(family=fam, size=12, weight="bold")
        self.f_h1 = tkfont.Font(family=fam, size=21, weight="bold")
        self.f_h2 = tkfont.Font(family=fam, size=13, weight="bold")
        self.f_mono = tkfont.Font(family=tkfont.nametofont("TkFixedFont").actual("family"), size=11)
        self.f_mono_s = tkfont.Font(family=self.f_mono.actual("family"), size=10)
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=TEXT, font=self.f_base, bordercolor=BORDER, lightcolor=BORDER,
                     darkcolor=BORDER, troughcolor=SURF2, focuscolor=CYAN, fieldbackground=SURF)
        st.configure("TFrame", background=BG)
        st.configure("Card.TFrame", background=SURF)
        st.configure("Soft.TFrame", background=SURF2)
        st.configure("Card.TLabel", background=SURF, foreground=TEXT)
        for kind, opts in {"Muted": {"foreground": MUTED, "font": self.f_small}, "H1": {"font": self.f_h1, "foreground": NAVY},
                           "H2": {"font": self.f_h2, "foreground": NAVY}, "Ok": {"foreground": OK, "font": self.f_bold},
                           "Err": {"foreground": ERR, "font": self.f_small}, "ErrB": {"foreground": ERR, "font": self.f_bold},
                           "Warn": {"foreground": WARN, "font": self.f_bold}, "Mono": {"font": self.f_mono},
                           "Bold": {"font": self.f_bold}}.items():
            st.configure(f"{kind}.Card.TLabel", **opts)
        st.configure("Soft.TLabel", background=SURF2, foreground=TEXT)
        st.configure("Card.TCheckbutton", background=SURF, foreground=TEXT, font=self.f_base)
        st.configure("Card.TRadiobutton", background=SURF, foreground=TEXT, font=self.f_base)
        for w in ("Card.TCheckbutton", "Card.TRadiobutton"):
            st.map(w, background=[("active", SURF)], indicatorcolor=[("selected", BLUE), ("!selected", SURF)])
        self._style_checkboxes(st)
        self.rounded = wt.Rounded(self, st, {       # botones, campos, tarjeta, paneles y etiquetas con esquinas redondeadas
            "bg": BG, "surf": SURF, "surf2": SURF2, "border": BORDER, "navy": NAVY, "blue": BLUE, "blue_dark": BLUE_DARK, "cyan": CYAN,
            "disabled": DISABLED_BG, "err": ERR, "danger_dark": "#8f1d17", "danger_off": "#d9a8a4",
            "ok_bg": OK_BG, "warn_bg": WARN_BG, "err_bg": ERR_BG})
        st.configure("TEntry", padding=6, fieldbackground=SURF)
        st.configure("TCombobox", padding=6, fieldbackground=SURF)
        st.map("TCombobox", fieldbackground=[("readonly", SURF)])
        for style in ("TButton", "Foot.TButton", "Soft.TButton"):          # secundarios: texto azul
            st.configure(style, padding=(16, 8), foreground=BLUE, font=self.f_base, anchor="center")
            st.map(style, foreground=[("disabled", "#9aa8c4"), ("active", BLUE_DARK)])
        st.configure("Compact.TButton", padding=(8, 3), width=0)          # sin el ancho mínimo de «clam»: deja sitio a la ruta
        st.configure("Compact.TEntry", padding=4)                           # campos del paso 2, algo más bajos
        st.configure("Compact.TCombobox", padding=4)
        for style in ("Primary.TButton", "FootPrimary.TButton", "FootDanger.TButton"):
            st.configure(style, padding=(22, 9), foreground="#ffffff", font=self.f_bold, anchor="center")
            st.map(style, foreground=[("disabled", "#ffffff"), ("active", "#ffffff")])
        for style, back in (("Cmd.TLabel", SURF), ("SoftCmd.TLabel", SURF2)):
            st.configure(style, foreground="#e8f1ff", background=back, font=self.f_mono, padding=(12, 7))
        for tone, color, back in (("Ok", OK, OK_BG), ("Warn", WARN, WARN_BG), ("Err", ERR, ERR_BG)):
            st.configure(f"{tone}.Banner.TLabel", foreground=color, background=back, font=self.f_bold, padding=(14, 7))
            st.configure(f"{tone}.Chip.TLabel", foreground=color, background=back, font=self.f_small, padding=(12, 3))
        st.configure("Horizontal.TProgressbar", background=BLUE, troughcolor=SURF2, bordercolor=SURF2, lightcolor=BLUE, darkcolor=BLUE)
        st.configure("Visible.Vertical.TScrollbar", background=SCROLL, troughcolor=SURF2, bordercolor=BORDER, arrowcolor=NAVY,
                     lightcolor=SCROLL, darkcolor=SCROLL, arrowsize=16, gripcount=0)
        st.map("Visible.Vertical.TScrollbar", background=[("active", BLUE), ("pressed", BLUE_DARK)])
        st.configure("Treeview", background=SURF, fieldbackground=SURF, rowheight=26, font=self.f_small, bordercolor=BORDER)
        st.configure("Treeview.Heading", background=SURF2, foreground=NAVY, font=self.f_bold, padding=6)
        st.map("Treeview", background=[("selected", "#dbe8fb")], foreground=[("selected", TEXT)])

    def _check_image(self, on: bool, fill: str, border: str) -> tk.PhotoImage:
        """Casilla de verificación dibujada aquí (con suavizado): cuadro redondeado y, si está marcada, un ✔ blanco. A la derecha
        queda un margen transparente que la separa del texto."""
        size = max(15, round(15 * self.winfo_fpixels("1p")))
        img = tk.PhotoImage(master=self, width=size + 8, height=max(size, self.f_base.metrics("linespace")))
        top = (img.height() - size) // 2
        radius, edge = size * 0.22, max(1.2, size * 0.09)
        tick = [(0.23 * size, 0.52 * size), (0.42 * size, 0.71 * size), (0.78 * size, 0.31 * size)]

        def inside(x, y, inset):
            lo, hi, r = inset, size - inset, max(radius - inset, 0)
            if not (lo <= x <= hi and lo <= y <= hi):
                return False
            cx, cy = min(max(x, lo + r), hi - r), min(max(y, lo + r), hi - r)
            return (x - cx) ** 2 + (y - cy) ** 2 <= r * r + 1e-9

        def on_tick(x, y):
            for (ax, ay), (bx, by) in zip(tick, tick[1:]):
                k = max(0.0, min(1.0, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)))
                if (x - ax - k * (bx - ax)) ** 2 + (y - ay - k * (by - ay)) ** 2 <= (size * 0.085) ** 2:
                    return True
            return False

        steps = (0.125, 0.375, 0.625, 0.875)
        for px in range(size):
            for py in range(size):
                samples, covered = [], 0
                for dx in steps:
                    for dy in steps:
                        x, y = px + dx, py + dy
                        if not inside(x, y, 0):
                            samples.append(SURF)
                            continue
                        covered += 1
                        samples.append(border if not inside(x, y, edge) else ("#ffffff" if on and on_tick(x, y) else fill))
                if covered:
                    rgb = [round(sum(int(c[i:i + 2], 16) for c in samples) / len(samples)) for i in (1, 3, 5)]
                    img.put("#" + "".join(f"{v:02x}" for v in rgb), (px, top + py))
        return img

    def _style_checkboxes(self, st: ttk.Style) -> None:
        """El tema «clam» marca las casillas con una ✕, que se lee como «excluido»: se reemplaza su indicador por uno con ✔."""
        self.check_images = {"off": self._check_image(False, SURF, SCROLL), "on": self._check_image(True, BLUE, BLUE),
                             "off_disabled": self._check_image(False, SURF2, BORDER),
                             "on_disabled": self._check_image(True, DISABLED_BG, DISABLED_BG)}
        im = self.check_images
        st.element_create("Cg3.Check.indicator", "image", im["off"], ("selected", "disabled", im["on_disabled"]),
                          ("disabled", im["off_disabled"]), ("selected", im["on"]), sticky="w")
        st.layout("Card.TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("Cg3.Check.indicator", {"side": "left", "sticky": "n"}),
            ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [("Checkbutton.label", {"sticky": "nswe"})]})]})])

    # ------------------------------------------------------------------ construcción
    def _image(self, name: str, shrink: int = 1) -> tk.PhotoImage | None:
        try:
            img = tk.PhotoImage(file=str(ASSETS / name))
        except tk.TclError:
            return None
        img = img.subsample(shrink) if shrink > 1 else img
        self._images.append(img)
        return img

    def _build(self) -> None:
        icon = self._image("apple-touch-icon.png")
        if icon:
            try:
                self.iconphoto(True, icon)
            except tk.TclError:
                pass
        head = tk.Frame(self, bg=SURF)
        head.pack(fill="x")
        logo = self._image("wordmark-256.png", 3)
        if logo:
            tk.Label(head, image=logo, bg=SURF).pack(side="left", padx=(24, 10), pady=10)
        tk.Label(head, text="Asistente de instalación", bg=SURF, fg=NAVY, font=self.f_h2).pack(side="left")
        self.lbl_head_right = tk.Label(head, text="", bg=SURF, fg=MUTED, font=self.f_small)
        self.lbl_head_right.pack(side="right", padx=24)
        self.strip = tk.Canvas(self, height=4, highlightthickness=0, bg=BG)
        self.strip.pack(fill="x")
        self.strip.bind("<Configure>", self._draw_strip)
        self.stepper = tk.Canvas(self, height=74, highlightthickness=0, bg=BG)
        self.stepper.pack(fill="x", padx=24, pady=(6, 0))
        self.stepper.bind("<Configure>", lambda e: self._draw_stepper())

        foot = tk.Frame(self, bg=BG)
        foot.pack(side="bottom", fill="x", padx=24, pady=(6, 14))
        self.btn_cancel = ttk.Button(foot, text="Cancelar", style="Foot.TButton", command=self._quit)
        self.btn_cancel.pack(side="left")
        self.btn_next = ttk.Button(foot, text="Siguiente  ›", style="FootPrimary.TButton", command=self.next)
        self.btn_next.pack(side="right")
        self.btn_prev = ttk.Button(foot, text="‹  Anterior", style="Foot.TButton", command=self.prev)
        self.btn_prev.pack(side="right", padx=10)

        self.card = ttk.Frame(self, style="Rounded.TFrame", padding=4)    # el margen deja a la vista las esquinas de la tarjeta
        self.card.pack(fill="both", expand=True, padx=24, pady=(3, 0))
        self.card.grid_rowconfigure(0, weight=1)
        self.card.grid_columnconfigure(0, weight=1)
        self.card.bind("<Configure>", self._rewrap)
        self.pages: list[ttk.Frame] = []
        for build in (self._pg_conn, self._pg_project, self._pg_review, self._pg_run, self._pg_done):
            f = ttk.Frame(self.card, style="Card.TFrame", padding=(32, 18, 32, 12))
            f.grid(row=0, column=0, sticky="nsew")
            f.grid_columnconfigure(0, weight=1)
            build(f)
            self.pages.append(f)

    def _draw_strip(self, _e=None) -> None:
        c, w = self.strip, max(self.strip.winfo_width(), 1)
        c.delete("all")
        cut = int(w * 0.62)
        for x in range(0, w, 3):
            col = _lerp(BLUE, CYAN, x / cut) if x < cut else _lerp(CYAN, ORANGE, (x - cut) / max(w - cut, 1))
            c.create_rectangle(x, 0, x + 3, 4, fill=col, outline=col)

    def _draw_stepper(self) -> None:
        c = self.stepper
        c.delete("all")
        names = STEPS[self.v_mode.get() if hasattr(self, "v_mode") else "install"]
        w = max(c.winfo_width(), 600)
        n = len(names)
        col = w / n
        for i, label in enumerate(names):
            cx, cy, r = col * i + col / 2, 24, 15
            if i < n - 1:
                c.create_line(cx + r + 4, cy, cx + col - r - 4, cy, fill=BLUE if i < self.page else BORDER, width=3)
            if i < self.page:
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=BLUE, outline=BLUE)
                c.create_text(cx, cy, text="✓", fill="#ffffff", font=self.f_bold)
            elif i == self.page:
                c.create_oval(cx - r - 3, cy - r - 3, cx + r + 3, cy + r + 3, fill=ORANGE, outline=ORANGE)
                c.create_text(cx, cy, text=str(i + 1), fill=NAVY, font=self.f_bold)
            else:
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=SURF, outline=BORDER, width=2)
                c.create_text(cx, cy, text=str(i + 1), fill=MUTED, font=self.f_bold)
            c.create_text(cx, cy + 32, text=label, fill=TEXT if i == self.page else MUTED,
                          font=self.f_bold if i == self.page else self.f_small)

    # ---- piezas reutilizables
    def L(self, parent, text: str = "", kind: str = "", wrap: bool = False, **kw) -> ttk.Label:
        lbl = ttk.Label(parent, text=text, style=f"{kind}.Card.TLabel" if kind else "Card.TLabel", justify="left", **kw)
        if wrap:
            self._wrap.append(lbl)
        return lbl

    def _tone(self, lbl: ttk.Label, kind: str) -> None:
        lbl.configure(style=f"{kind}.Card.TLabel" if kind else "Card.TLabel")

    def _rewrap(self, e) -> None:
        for lbl in self._wrap:
            lbl.configure(wraplength=max(e.width - 90, 300))
        ttk.Style(self).configure("Card.TCheckbutton", wraplength=max(e.width - 120, 300))

    def _wrap_side_checks(self, e) -> None:
        """Casillas de la columna derecha del paso 2: el texto que no cabe pasa a otra línea (las de capa van sangradas)."""
        room = e.width - self.check_images["off"].width() - 8
        st = ttk.Style(self)
        st.configure("Side.Card.TCheckbutton", wraplength=max(room, 200))
        st.configure("Sub.Card.TCheckbutton", wraplength=max(room - 22, 180))

    def _head(self, f, title: str, sub: str, gap: int = 12) -> None:
        self.L(f, title, "H1").grid(row=0, column=0, columnspan=2, sticky="w")
        self.L(f, sub, "Muted", wrap=True).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, gap))

    def _text(self, parent, height: int, small: bool = False) -> tk.Text:
        """Cuadro de texto de solo lectura dentro de un panel redondeado. Se coloca `t.box` (no `t`) en la página."""
        box = ttk.Frame(parent, style="Panel.TFrame", padding=4)
        box.grid_rowconfigure(0, weight=1)
        box.grid_columnconfigure(0, weight=1)
        t = tk.Text(box, height=height, wrap="word", state="disabled", relief="flat", bg=SURF2, fg=TEXT, padx=8, pady=6,
                    font=self.f_mono_s if small else self.f_mono, highlightthickness=0, borderwidth=0, takefocus=0)
        t.grid(row=0, column=0, sticky="nsew")
        t.box = box
        return t

    @staticmethod
    def _set_text(t: tk.Text, text: str, color: str = TEXT) -> None:
        t.configure(state="normal", fg=color)
        t.delete("1.0", "end")
        t.insert("1.0", text)
        t.configure(state="disabled")

    def _copy(self, text: str, btn: ttk.Button) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        old = btn.cget("text")
        btn.configure(text="Copiado ✓")
        self.after(1500, lambda: btn.configure(text=old))

    def _cmd_row(self, parent, row: int, title: str, cmd: str, compact: bool = False) -> None:
        """Título y comando con botón «Copiar». `compact`: todo en una línea (título a la izquierda), para cuando hay muchos pasos."""
        if compact:
            fr = ttk.Frame(parent, style="Card.TFrame")
            fr.grid(row=row * 2, column=0, columnspan=1, sticky="we", pady=(6, 0))
            fr.grid_columnconfigure(1, weight=1)
            self.L(fr, title, "Muted", wraplength=300).grid(row=0, column=0, sticky="w", padx=(0, 10))
            base = 1
        else:
            self.L(parent, title, "Muted").grid(row=row * 2, column=0, sticky="w", pady=(8, 0))
            fr = ttk.Frame(parent, style="Card.TFrame")
            fr.grid(row=row * 2 + 1, column=0, sticky="we")
            fr.grid_columnconfigure(0, weight=1)
            base = 0
        t = ttk.Label(fr, text=cmd, style="Cmd.TLabel", anchor="w")
        t.grid(row=0, column=base, sticky="we")
        b = ttk.Button(fr, text="Copiar")
        b.configure(command=lambda: self._copy(cmd, b))
        b.grid(row=0, column=base + 1, padx=(8, 0))

    # ---- paso 1: conexión
    def _pg_conn(self, f) -> None:
        self._head(f, "Conexión con AWS", "Elija el perfil de ~/.aws con el que se instalará. El asistente no guarda credenciales.")
        form = ttk.Frame(f, style="Card.TFrame")
        form.grid(row=2, column=0, sticky="we")
        self.L(form, "Perfil de ~/.aws", "Bold").grid(row=0, column=0, sticky="w")
        self.L(form, "Región", "Bold").grid(row=0, column=1, sticky="w", padx=(18, 0))
        self.cb_profile = ttk.Combobox(form, textvariable=self.v_profile, values=[p["name"] for p in self.profiles], width=30)
        self.cb_profile.grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.cb_profile.bind("<<ComboboxSelected>>", lambda e: self._fill_region_from_profile(force=True))
        self.cb_region = ttk.Combobox(form, textvariable=self.v_region, values=uiconn.DEFAULT_REGIONS, width=18)
        self.cb_region.grid(row=1, column=1, sticky="w", padx=(18, 0), pady=(2, 0))
        self.btn_connect = ttk.Button(form, text="Conectar y verificar", style="Primary.TButton", command=self.connect)
        self.btn_connect.grid(row=1, column=2, padx=(18, 0))
        self.lbl_profile_hint = self.L(form, "", "Muted")
        self.lbl_profile_hint.grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))

        self.conn_box = ttk.Frame(f, style="Panel.TFrame", padding=4)
        self.conn_box.grid(row=3, column=0, sticky="we", pady=(16, 0))
        inner = ttk.Frame(self.conn_box, style="Soft.TFrame", padding=10)
        inner.pack(fill="x")
        self.lbl_identity = ttk.Label(inner, text="Aún sin verificar. Pulse «Conectar y verificar».", style="Soft.TLabel", justify="left")
        self.lbl_identity.pack(anchor="w")
        self.lbl_perm = ttk.Label(inner, text="", style="Soft.TLabel", justify="left")
        self.lbl_perm.pack(anchor="w", pady=(6, 0))
        self._wrap += [self.lbl_identity, self.lbl_perm]
        self.fr_error = ttk.Frame(inner, style="Soft.TFrame")
        self.lbl_err_detail = ttk.Label(self.fr_error, text="", style="Soft.TLabel", justify="left")
        self.lbl_err_detail.pack(anchor="w")
        self._wrap.append(self.lbl_err_detail)
        self.fr_err_cmd = ttk.Frame(self.fr_error, style="Soft.TFrame")
        self.lbl_err_cmd = ttk.Label(self.fr_err_cmd, text="", style="SoftCmd.TLabel")
        self.lbl_err_cmd.pack(side="left")
        self.btn_err_copy = ttk.Button(self.fr_err_cmd, text="Copiar", style="Soft.TButton")
        self.btn_err_copy.pack(side="left", padx=8)
        self.chk_force = ttk.Checkbutton(inner, style="Card.TCheckbutton", variable=self.v_force,
                                         text="Continuar aunque falten permisos (la simulación no ve SCP ni límites y puede equivocarse)")
        self.chk_force.configure(style="Card.TCheckbutton")

        self.mode_box = ttk.Frame(f, style="Card.TFrame")
        self.mode_box.grid(row=4, column=0, sticky="we", pady=(18, 0))
        self.L(self.mode_box, "¿Qué desea hacer?", "H2").pack(anchor="w")
        ttk.Radiobutton(self.mode_box, style="Card.TRadiobutton", variable=self.v_mode, value="install",
                        text="Instalar o actualizar el proyecto en esta cuenta").pack(anchor="w", pady=(6, 0))
        ttk.Radiobutton(self.mode_box, style="Card.TRadiobutton", variable=self.v_mode, value="uninstall",
                        text="Desinstalar el proyecto (los buckets no se borran)").pack(anchor="w", pady=(2, 0))
        self.mode_box.grid_remove()

    def _fill_region_from_profile(self, force: bool = False) -> None:
        by = {p["name"]: p for p in self.profiles}
        p = by.get(self.v_profile.get().strip())
        if p and p["region"] and (force or not self.v_region.get().strip()):
            self.v_region.set(p["region"])

    def _conn_inputs_changed(self) -> None:
        if self._quiet:
            return
        if self.identity and (self.v_profile.get().strip(), self.v_region.get().strip()) != self._conn_key:
            self._reset_connection()
        p = next((x for x in self.profiles if x["name"] == self.v_profile.get().strip()), None)
        hint = ""
        if p and p["sso"]:
            hint = "Este perfil usa SSO: si la sesión caducó, ejecute `aws sso login --profile " + p["name"] + "` antes de conectar."
        elif self.profiles and self.v_profile.get().strip() and not p:
            hint = "Ese perfil no aparece en ~/.aws."
        self.lbl_profile_hint.configure(text=hint)

    def _reset_connection(self) -> None:
        self.sess = self.clients = self.identity = self.perm = None
        self.v_force.set(False)
        self.v_confirm_account.set(False)
        self._render_conn()
        self._refresh_nav()

    def connect(self) -> None:
        profile, region = self.v_profile.get().strip(), self.v_region.get().strip()      # Tk solo desde el hilo principal
        self._show_conn_error(None)
        if region and not uiconn.REGION_RE.match(region):
            self._show_conn_error(uiconn.ConnError("region_invalida", f"La región «{region}» no es válida", "Use el formato us-east-1."))
            return
        self.identity = self.perm = None
        self._conn_key = (profile, region)

        def work():
            sess, c = self._session_factory(profile, region)
            ident = core.whoami(c)
            return sess, c, ident, core.check_permissions(c, ident["arn"])

        def done(r):
            self.sess, self.clients, self.identity, self.perm = r
            if not region and self.clients.region:                 # la región salió del perfil: se muestra en el formulario
                self._quiet = True
                self.v_region.set(self.clients.region)
                self._quiet = False
            self._conn_key = (profile, self.v_region.get().strip())
            self._render_conn()
            self._refresh_nav()
            self.write_log(f"Cuenta {self.identity['account']} — permisos: {self.perm['state']}")

        def fail(e):
            self._conn_key = None
            self._show_conn_error(uiconn.classify(e, profile))
            self._render_conn()
        self.run_bg(work, done, fail, "Verificando credenciales y permisos…")

    def _show_conn_error(self, err: uiconn.ConnError | None) -> None:
        self._has_conn_error = err is not None
        if err is None:
            self.fr_error.pack_forget()
            return
        self.lbl_identity.configure(text=f"✘ {err.title}", foreground=ERR, font=self.f_bold)
        self.lbl_perm.configure(text="")
        self.lbl_err_detail.configure(text=err.detail)
        self.fr_error.pack(anchor="w", fill="x", pady=(6, 0))
        self.fr_err_cmd.pack_forget()
        if err.command:
            self.lbl_err_cmd.configure(text=err.command)
            self.btn_err_copy.configure(command=lambda: self._copy(err.command, self.btn_err_copy))
            self.fr_err_cmd.pack(anchor="w", pady=(8, 0))
        self.chk_force.pack_forget()
        self.mode_box.grid_remove()

    def _render_conn(self) -> None:
        if not self.identity:
            self.chk_force.pack_forget()
            self.mode_box.grid_remove()
            if not self._has_conn_error:
                self.lbl_identity.configure(text="Aún sin verificar. Pulse «Conectar y verificar».", foreground=TEXT, font=self.f_base)
                self.lbl_perm.configure(text="")
            return
        self.fr_error.pack_forget()
        self.lbl_identity.configure(text=f"✔ Credenciales válidas — cuenta {self.identity['account']}, región "
                                    f"{self.clients.region or '(sin región: indíquela)'}\n{self.identity['arn']}", foreground=OK, font=self.f_bold)
        color = {"ok": OK, "denied": ERR, "unknown": WARN}[self.perm["state"]]
        mark = {"ok": "✔", "denied": "✘", "unknown": "?"}[self.perm["state"]]
        miss = self.perm["missing"]
        extra = ("\nFaltan: " + ", ".join(miss[:8]) + (f" … y {len(miss) - 8} más" if len(miss) > 8 else "")) if miss else ""
        self.lbl_perm.configure(text=f"{mark} Permisos: {self.perm['detail']}{extra}", foreground=color, font=self.f_small)
        if self.perm["state"] == "denied":
            self.chk_force.pack(anchor="w", pady=(8, 0))
        else:
            self.chk_force.pack_forget()
        self.mode_box.grid()

    # ---- paso 2: proyecto
    def _pg_project(self, f) -> None:
        f.configure(padding=(32, 6, 32, 4))                   # es la página más alta: debe caber en la ventana mínima
        self._head(f, "Proyecto", "El proyecto es el prefijo de todos los recursos (buckets, stack, Lambda…).",
                   gap=2)
        form = ttk.Frame(f, style="Card.TFrame")
        form.grid(row=2, column=0, sticky="we")
        self.err_lbl: dict[str, ttk.Label] = {}
        fields = [("project", "Proyecto", "3-24 caracteres: minúsculas, dígitos y guiones. Ej.: acme-lake", self.v_project, 26),
                  ("env", "Ambiente", "Ej.: dev, prd (1-8 caracteres)", self.v_env, 12),
                  ("email", "Correo de alertas (opcional)", "Recibirá un correo de confirmación de SNS", self.v_email, 34),
                  ("cycle", "Minutos entre ciclos del Planner", "Busca archivos nuevos (por defecto 15)", self.v_cycle, 8)]
        for i, (key, label, hint, var, width) in enumerate(fields):
            r = i * 3
            self.L(form, label, "Bold").grid(row=r, column=0, sticky="w")
            beside = {"env": 220, "cycle": 270}.get(key)        # campos cortos: la ayuda (o el error) va a su lado y ahorra alto
            box = form
            if beside:
                box = ttk.Frame(form, style="Card.TFrame")
                box.grid(row=r + 1, column=0, sticky="w", pady=(2, 0))
            if key == "env":
                w = ttk.Combobox(box, textvariable=var, values=["dev", "prd"], width=width, style="Compact.TCombobox")
            else:
                w = ttk.Entry(box, textvariable=var, width=width, style="Compact.TEntry")
            e = self.L(box, hint, "Muted", wraplength=beside or LEFT_W)
            if beside:
                w.pack(side="left")
                e.pack(side="left", padx=(10, 0))
            else:
                w.grid(row=r + 1, column=0, sticky="w", pady=(2, 0))
                e.grid(row=r + 2, column=0, sticky="w")
            self.err_lbl[key] = e
            self._hints = getattr(self, "_hints", {})
            self._hints[key] = hint
            if key == "project":
                self.ent_project = w
        side = ttk.Frame(f, style="Card.TFrame")                # columna derecha: usa todo el alto de la página
        side.grid(row=2, column=1, rowspan=2, sticky="nsew", padx=(28, 0))
        f.grid_columnconfigure(0, weight=0)
        f.grid_columnconfigure(1, weight=1)
        side.bind("<Configure>", self._wrap_side_checks)
        self.lbl_comp_title = self.L(side, "Componentes a instalar", "H2")
        self.lbl_comp_title.pack(anchor="w")
        self.chk_ing = ttk.Checkbutton(side, style="Side.Card.TCheckbutton", variable=self.v_comp_ingesta, text="Ingesta (Planner y jobs de Glue)")
        self.chk_ing.pack(anchor="w", pady=(2, 0))
        self.chk_anon = ttk.Checkbutton(side, style="Side.Card.TCheckbutton", variable=self.v_comp_anon,
                                        text="Anonimización (módulo independiente de la ingesta)")
        self.chk_anon.pack(anchor="w")
        self.fr_layers = ttk.Frame(side, style="Card.TFrame")
        self.fr_layers.pack(anchor="w", padx=(22, 0))
        ttk.Checkbutton(self.fr_layers, style="Sub.Card.TCheckbutton", variable=self.v_layer_landing,
                        text="Leer de landing (camino 1: lo que deja la ingesta)").pack(anchor="w")
        ttk.Checkbutton(self.fr_layers, style="Sub.Card.TCheckbutton", variable=self.v_layer_staging,
                        text="Leer de staging (camino 2: lo que deja la curación; se crea si no existe)").pack(anchor="w")
        ttk.Checkbutton(self.fr_layers, style="Sub.Card.TCheckbutton", variable=self.v_create_key,
                        text="Crear la versión 1 de la llave (nadie la ve)").pack(anchor="w")
        self.err_lbl["components"] = self.L(side, "", "Muted", wraplength=300)       # solo ocupa lugar cuando hay un error
        self._hints["components"] = ""
        self.lbl_preview_title = self.L(side, "Recursos que se crearán", "H2")
        self.lbl_preview_title.pack(anchor="w", pady=(6, 0))
        self.preview = self._text(side, PREVIEW_LINES, small=True)  # crece con la ventana; lo que no cabe se ve con la barra
        self.preview.configure(width=20)                            # el ancho lo da la columna, no el texto
        self.preview.box.pack(fill="both", expand=True, pady=(4, 0))
        self.preview_scroll = ttk.Scrollbar(self.preview.box, orient="vertical", style="Visible.Vertical.TScrollbar", command=self.preview.yview)
        self.preview_scroll.grid(row=0, column=1, sticky="ns")      # siempre visible
        self.preview.configure(yscrollcommand=self.preview_scroll.set)
        f.grid_rowconfigure(3, weight=1)
        tf = ttk.Frame(f, style="Card.TFrame")
        tf.grid(row=3, column=0, sticky="new")
        tf.grid_columnconfigure(0, weight=1)
        self.L(tf, "Archivo cg3.toml", "Bold").grid(row=0, column=0, sticky="w")
        ttk.Entry(tf, textvariable=self.v_toml, width=12, style="Compact.TEntry").grid(row=1, column=0, sticky="we", pady=(2, 0))   # se estira con la columna
        ttk.Button(tf, text="Examinar…", style="Compact.TButton", command=self._browse_toml).grid(row=1, column=1, padx=(8, 0))
        ttk.Button(tf, text="Cargar valores", style="Compact.TButton", command=self._load_existing_toml).grid(row=1, column=2, padx=(8, 0))
        self.lbl_toml = self.L(tf, "", "Muted", wraplength=LEFT_W)
        self.lbl_toml.grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 0))

    def _browse_toml(self) -> None:
        p = filedialog.asksaveasfilename(initialfile="cg3.toml", defaultextension=".toml", filetypes=[("TOML", "*.toml")])
        if p:
            self.v_toml.set(p)
            self._load_existing_toml()

    def _load_existing_toml(self) -> None:
        p = Path(self.v_toml.get().strip())
        if not p.is_file():
            return
        try:
            st = settings.load(str(p))
        except settings.SettingsError:
            return                                             # el error se muestra en el paso 2 (_project_errors)
        self.v_project.set(st.project or "")
        if st.region:
            self.v_region.set(st.region)
        if st.profile and any(x["name"] == st.profile for x in self.profiles):
            self.v_profile.set(st.profile)
        self.v_email.set(st.alert_email)
        self.v_cycle.set(str(st.cycle_minutes))

    def _toml_settings(self):
        p = Path(self.v_toml.get().strip())
        if not p.is_file():
            return None
        return settings.load(str(p))

    def components(self) -> wa.Components:
        """Selección del paso 2. Lanza ValueError si no es válida (ningún componente, o anonimización sin capa de origen)."""
        layers = tuple(x for x, v in (("landing", self.v_layer_landing), ("staging", self.v_layer_staging)) if v.get())
        uninstall = self.v_mode.get() == "uninstall"
        return wa.Components(ingesta=self.v_comp_ingesta.get(), anon=self.v_comp_anon.get(),
                             layers=layers or (("landing",) if uninstall else ()), create_key=self.v_create_key.get())

    def compute_names(self) -> Names:
        st = self._toml_settings()
        env = self.v_env.get().strip()
        return Names(self.v_project.get().strip() or None, env or None, st.overrides(env) if st and env else {})

    def _project_errors(self) -> dict[str, str]:
        errs: dict[str, str] = {}
        proj, env = self.v_project.get().strip(), self.v_env.get().strip()
        if not proj or proj == PLACEHOLDER_PROJECT:
            errs["project"] = "Escriba el nombre del proyecto."
        else:
            try:
                check_project(proj)
            except ValueError as e:
                errs["project"] = str(e)
        if not env or env == PLACEHOLDER_ENV:
            errs["env"] = "Indique el ambiente (p. ej. dev)."
        else:
            try:
                check_env(env)
            except ValueError as e:
                errs["env"] = str(e)
        email = self.v_email.get().strip()
        if email and not EMAIL_RE.match(email):
            errs["email"] = "Escriba un correo válido (p. ej. datos@acme.example) o déjelo vacío."
        try:
            n = int(self.v_cycle.get().strip())
            if not 1 <= n <= 1440:
                raise ValueError
        except ValueError:
            errs["cycle"] = "Escriba un número entero de minutos entre 1 y 1440."
        try:
            self.components()
        except ValueError:
            errs["components"] = ("Elija al menos un componente." if not (self.v_comp_ingesta.get() or self.v_comp_anon.get())
                                  else "Elija al menos una capa de origen (landing o staging).")
        try:
            self._toml_settings()
            if not errs.keys() & {"project", "env"}:
                self.compute_names()
        except (settings.SettingsError, ValueError) as e:
            path = Path(self.v_toml.get().strip())
            msg = str(e).replace(str(path), path.name)       # la ruta completa ya está en el campo: así el mensaje cabe
            errs["toml"] = msg if msg.startswith(path.name) else f"{path.name}: {msg}"
        return errs

    def _toml_state(self) -> str:
        """missing | same | differs | invalid, comparando el archivo con el formulario."""
        p = Path(self.v_toml.get().strip())
        if not p.is_file():
            return "missing"
        try:
            st = settings.load(str(p))
        except settings.SettingsError:
            return "invalid"
        try:
            cycle = int(self.v_cycle.get().strip())
        except ValueError:
            cycle = -1
        same = (st.project, st.region or "", st.alert_email, st.cycle_minutes) == (
            self.v_project.get().strip(), self.v_region.get().strip(), self.v_email.get().strip(), cycle)
        return "same" if same else "differs"

    def _project_changed(self) -> None:
        errs = self._project_errors()
        for key, lbl in self.err_lbl.items():
            if key in errs:
                lbl.configure(text="✘ " + errs[key], style="Err.Card.TLabel")
            else:
                lbl.configure(text=self._hints[key], style="Muted.Card.TLabel")
        if "components" in errs:
            self.err_lbl["components"].pack(anchor="w", before=self.lbl_preview_title)
        else:
            self.err_lbl["components"].pack_forget()
        uninstall = self.v_mode.get() == "uninstall"
        self.lbl_comp_title.configure(text="Componentes a desinstalar" if uninstall else "Componentes a instalar")
        if self.v_comp_anon.get() and not uninstall:
            self.fr_layers.pack(anchor="w", padx=(22, 0), after=self.chk_anon)
        else:
            self.fr_layers.pack_forget()
        lines, color = [], TEXT
        if errs.keys() & {"project", "env", "toml"}:
            lines, color = ["Complete el proyecto y el ambiente para ver los nombres."], MUTED
        else:
            n = self.compute_names()
            try:
                comp = self.components()
            except ValueError:
                comp = None
            if comp is None:
                lines, color = ["Elija qué componentes."], MUTED
            else:
                roles = ["artifacts"] + (["input", "landing"] if comp.ingesta else (["landing"] if "landing" in comp.layers else [])) + \
                    (["staging"] if comp.anon and "staging" in comp.layers else []) + (["analytics"] if comp.anon else []) + ["logs_qa"]
                lines = ["Buckets:", *[f"  {k:9s} {n.buckets[k]}" for k in roles]]
                if comp.ingesta:
                    lines += ["Ingesta:", f"  stack     {n.stack}", f"  planner   {n.planner_function}", f"  athena    {n.workgroup}"]
                if comp.anon:
                    lines += ["Anonimización:", f"  stack     {n.anon_stack}", f"  trigger   {n.anon_function}",
                              f"  llaves    {n.anon_secret}/<n>"]
        self._set_text(self.preview, "\n".join(lines), color)
        state = self._toml_state()
        msg, tone = {"missing": ("cg3.toml aún no existe: se creará en el paso 3.", "Muted"),
                     "same": ("✔ cg3.toml existe y coincide con estos valores.", "Ok"),
                     "differs": ("cg3.toml difiere de estos valores: podrá actualizarlo en el paso 3.", "Warn"),
                     "invalid": ("✘ cg3.toml existe pero no es válido: corríjalo o elija otro archivo.", "ErrB")}[state]
        if "toml" in errs:
            msg, tone = "✘ " + errs["toml"], "ErrB"
        self.lbl_toml.configure(text=msg, style=f"{tone}.Card.TLabel")
        self._project_errs = errs
        self._refresh_nav()

    # ---- paso 3: revisión
    def _pg_review(self, f) -> None:
        # En ventanas bajas se encoge solo la fila central (la tabla): las casillas de confirmación, que habilitan «Instalar», nunca se tapan.
        f.configure(padding=(32, 6, 32, 4))
        self.lbl_review_title = self.L(f, "Revisión", "H1")
        self.lbl_review_title.grid(row=0, column=0, sticky="w")
        self.lbl_review_sub = self.L(f, "", "Muted", wrap=True)
        self.lbl_review_sub.grid(row=1, column=0, sticky="w", pady=(2, 2))
        self.fr_install = ttk.Frame(f, style="Card.TFrame")
        self.fr_install.grid(row=2, column=0, sticky="new")          # no se estira: con espacio de sobra conserva su alto
        self.fr_install.grid_columnconfigure(1, weight=1)
        self.rv: dict[str, ttk.Label] = {}
        for i, (k, label) in enumerate([("account", "Cuenta · región · perfil"), ("project", "Proyecto / ambiente"),
                                        ("email", "Correo de alertas"), ("cycle", "Componentes")]):
            self.L(self.fr_install, label, "Muted").grid(row=i, column=0, sticky="w", padx=(0, 20), pady=0)
            self.rv[k] = self.L(self.fr_install, "", "Bold")
            self.rv[k].grid(row=i, column=1, sticky="w", pady=0)
        table = ttk.Frame(self.fr_install, style="Card.TFrame")
        table.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=(4, 0))
        table.grid_rowconfigure(0, weight=1)
        table.grid_columnconfigure(0, weight=1)
        self.fr_install.grid_rowconfigure(4, weight=1)
        self.tree_buckets = ttk.Treeview(table, columns=("bucket", "accion", "escribe", "lee"), height=6, selectmode="none")
        for col, text, width in (("#0", "Rol", 70), ("bucket", "Bucket", 210), ("accion", "Se hará", 56), ("escribe", "Escribe", 190), ("lee", "Lee", 190)):
            self.tree_buckets.heading(col, text=text, anchor="w")
            self.tree_buckets.column(col, width=width, anchor="w", stretch=col in ("escribe", "lee"))
        self.tree_buckets.tag_configure("crear", foreground=BLUE)
        self.tree_buckets.tag_configure("falta", foreground=ERR)
        self.tree_buckets.grid(row=0, column=0, sticky="nsew")
        self.tree_scroll = ttk.Scrollbar(table, orient="vertical", style="Visible.Vertical.TScrollbar", command=self.tree_buckets.yview)
        self.tree_scroll.grid(row=0, column=1, sticky="ns")
        self.tree_buckets.configure(yscrollcommand=self.tree_scroll.set)
        self.lbl_state = self.L(self.fr_install, "Consultando el estado en AWS…", "Muted", wrap=True)
        self.lbl_state.grid(row=7, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self.fr_confirm = ttk.Frame(f, style="Card.TFrame")          # fuera de la fila que se encoge
        self.fr_confirm.grid(row=3, column=0, sticky="we")
        self.chk_perm = ttk.Checkbutton(self.fr_confirm, style="Card.TCheckbutton", variable=self.v_force_perm,
                                        text="Continuar aunque falten esos permisos (la instalación puede fallar a medias)")
        self.chk_toml = ttk.Checkbutton(self.fr_confirm, style="Card.TCheckbutton", variable=self.v_write_toml, text="")
        self.chk_toml.grid(row=1, column=0, sticky="w")
        self.chk_account = ttk.Checkbutton(self.fr_confirm, style="Card.TCheckbutton", variable=self.v_confirm_account, text="")
        self.chk_account.grid(row=2, column=0, sticky="w")

        self.fr_uninstall = ttk.Frame(f, style="Card.TFrame")
        self.fr_uninstall.grid(row=2, column=0, sticky="nsew")
        self.fr_uninstall.grid_columnconfigure(0, weight=1)
        self.fr_uninstall.grid_rowconfigure(0, weight=1)             # en ventanas bajas se encoge el plan, no el campo de confirmación
        self.plan_text = self._text(self.fr_uninstall, 12)
        self.plan_text.box.grid(row=0, column=0, sticky="nsew")
        self.lbl_typed = self.L(self.fr_uninstall, "", "Bold")
        self.lbl_typed.grid(row=1, column=0, sticky="w", pady=(12, 2))
        self.ent_typed = ttk.Entry(self.fr_uninstall, textvariable=self.v_typed, width=30)
        self.ent_typed.grid(row=2, column=0, sticky="w")
        self.lbl_review_err = self.L(f, "", "ErrB", wrap=True)
        self.lbl_review_err.grid(row=4, column=0, sticky="w", pady=(2, 0))
        self.lbl_review_err.grid_remove()                            # solo ocupa lugar cuando hay un error
        self.btn_review_retry = ttk.Button(f, text="Reintentar", command=self._review_load)
        f.grid_rowconfigure(2, weight=1)

    def _review_error(self, text: str) -> None:
        self.lbl_review_err.configure(text=text)
        if text:
            self.lbl_review_err.grid()
        else:
            self.lbl_review_err.grid_remove()

    def _review_enter(self) -> None:
        uninstall = self.v_mode.get() == "uninstall"
        self.v_confirm_account.set(False)
        self.v_typed.set("")
        self.plan = None
        self.summary = None
        self._review_error("")
        self.btn_review_retry.grid_remove()
        n = self.compute_names()
        if uninstall:
            self.lbl_review_title.configure(text="Revisión de la desinstalación")
            self.lbl_review_sub.configure(text="Esto es lo que se eliminará y lo que se conservará. La acción no se puede deshacer.")
            self.fr_install.grid_remove()
            self.fr_confirm.grid_remove()
            self.fr_uninstall.grid()
            self.lbl_typed.configure(text=f"Para confirmar, escriba el nombre del proyecto ({n.project}):")
            self._set_text(self.plan_text, "Calculando qué se eliminará…", MUTED)
        else:
            self.lbl_review_title.configure(text="Revisión de la instalación")
            self.lbl_review_sub.configure(text="Compruebe que todo es correcto. Al pulsar «Instalar» se crearán o actualizarán los recursos en AWS.")
            self.fr_uninstall.grid_remove()
            self.fr_install.grid()
            self.fr_confirm.grid()
            self.rv["account"].configure(text=f"{self.identity['account']} · {self.clients.region or '—'} · "
                                         f"{self.v_profile.get().strip() or '(por defecto)'}")
            self.rv["project"].configure(text=f"{n.project} / {n.env}")
            self.rv["email"].configure(text=self.v_email.get().strip() or "— (sin alertas por correo)")
            comp = self.components()
            self.rv["cycle"].configure(text=" · ".join(
                ([f"Ingesta (Planner cada {self.v_cycle.get().strip()} min)"] if comp.ingesta else []) +
                ([f"Anonimización (desde {' y '.join(comp.layers)})"] if comp.anon else [])))
            self.tree_buckets.delete(*self.tree_buckets.get_children())
            self.chk_perm.grid_remove()
            self.v_force_perm.set(False)
            self.problems = []
            self.anon_perm = None
            self.chk_account.configure(text=f"Confirmo que la cuenta {self.identity['account']} y la región "
                                       f"{self.clients.region} son las correctas")
            state = self._toml_state()
            if state == "same":
                self.chk_toml.grid_remove()
            else:
                self.chk_toml.grid()
                self.v_write_toml.set(True)
                self.chk_toml.configure(text=("Crear cg3.toml con estos valores" if state == "missing" else
                                              "Actualizar cg3.toml con estos valores (se reemplaza el archivo)") +
                                        f"\n{Path(self.v_toml.get().strip())}")
            self._tone(self.lbl_state, "Muted")
            self.lbl_state.configure(text="Consultando el estado actual en AWS…")
        self._review_load()

    def _review_load(self) -> None:
        names, toml = self.compute_names(), Path(self.v_toml.get().strip())
        c, account = self.clients, self.identity["account"]
        self._review_error("")
        self.btn_review_retry.grid_remove()

        def fail(e):
            err = uiconn.classify(e, self.v_profile.get().strip())
            self._review_error(f"✘ {err.title}. {err.detail}")
            self.btn_review_retry.grid(row=5, column=0, sticky="w", pady=(4, 0))
            if self.v_mode.get() == "uninstall":
                self._set_text(self.plan_text, "No se pudo calcular el plan.", ERR)
            else:
                self.lbl_state.configure(text="No se pudo consultar el estado actual.")
        comp = self.components()
        if self.v_mode.get() == "uninstall":
            def done(plans):
                self.plans = plans
                self.plan = plans
                will, keep = ["SE ELIMINARÁ:"], ["", "NO SE ELIMINARÁ (bórrelo usted, sabiendo lo que implica):"]
                for key, label in (("anonimizacion", "Anonimización"), ("ingesta", "Ingesta")):
                    p = plans.get(key)
                    if p is None:
                        continue
                    will.append(f"{label}:")
                    will.append(f"  • Stack {p['stack']}" if p["stack"] else "  • (no hay stack)")
                    will += [f"      – {r}" for r in p["stack_resources"]]
                    will += [f"  • Job de Glue {j}" for j in p["jobs"]] + [f"  • Grupo de logs {p['log_group']}"]
                    if key == "ingesta":
                        keep += [f"  • bucket {b['name']}" + ("" if b["managed"] else "  (no es de cg3)") for b in p["buckets"]]
                    else:
                        keep += [f"  • bucket {b['name']}" for b in p["buckets"]] + [f"  • secreto de llave {x}" for x in p["secrets"]] + \
                                [f"  • CMK {k}" for k in p["kms_keys"]]
                self._set_text(self.plan_text, "\n".join(will + keep))
                self._refresh_nav()
            self.run_bg(lambda: wa.components_uninstall_plan(names, c, account, ingesta=comp.ingesta, anon=comp.anon), done, fail,
                        "Calculando qué se eliminará…")
        else:
            def work():
                sts = wa.components_status(names, c, toml if toml.exists() else None, account, comp)
                rows = wa.bucket_table(names, c, comp)
                problems = wa.install_problems(names, c, comp)
                perm = core.check_permissions(c, self.identity["arn"], wa.required_actions(comp)) if comp.anon else None
                return sts, rows, problems, perm

            def done(r):
                sts, rows, problems, perm = r
                self.statuses, self.problems, self.anon_perm = sts, problems, perm
                self.summary = self._combine(sts, comp)
                for row in rows:
                    self.tree_buckets.insert("", "end", text=row["role"], tags=(row["action"],), values=(
                        row["name"], row["action"], row["writer"], row["reader"]))
                lines = []
                if comp.ingesta and not comp.anon:                        # la ingesta sola: los mensajes de siempre
                    summ = sts["ingesta"][1]
                    lines.append("ℹ El proyecto ya está instalado: se actualizará la plantilla y el código del Planner." if summ["installed"] else
                                 (f"⚠ Instalación parcial (stack: {summ.get('stack_status') or 'no existe'}): se completará." if summ["partial"]
                                  else "No hay nada instalado con este proyecto y ambiente: se creará todo."))
                else:
                    for key, label in (("ingesta", "Ingesta"), ("anon", "Anonimización")):
                        if key in sts and ((key == "ingesta" and comp.ingesta) or (key == "anon" and comp.anon)):
                            summ = sts[key][1]
                            lines.append(f"{label}: " + ("ℹ ya instalada: se actualizará la plantilla y el código." if summ["installed"] else
                                                          (f"⚠ instalación parcial (stack: {summ.get('stack_status') or 'no existe'}): se completará."
                                                           if summ["partial"] else "no hay nada instalado: se creará todo.")))
                if comp.anon and comp.create_key:
                    have = sts.get("anon", (None, {}))[1].get("key_versions") if "anon" in sts else None
                    lines.append("Llave: " + (f"ya existen las versiones {have}: no se crea otra." if have else "se creará la versión 1 (si su rol puede)."))
                for pr in problems:
                    lines.append("✘ " + pr)
                self.lbl_state.configure(text="\n".join(lines))
                self._tone(self.lbl_state, "ErrB" if problems else ("Warn" if any("parcial" in x for x in lines) else "Muted"))
                if perm and perm["state"] == "denied":
                    self._review_error("✘ Faltan permisos para la anonimización: " + ", ".join(perm["missing"][:6]) +
                                       ("…" if len(perm["missing"]) > 6 else ""))
                    self.chk_perm.grid(row=0, column=0, sticky="w")
                self._refresh_nav()
            self.run_bg(work, done, fail, "Consultando el estado en AWS…")

    def _combine(self, sts: dict, comp: wa.Components) -> dict:
        """Resumen único de los componentes elegidos: instalado = todos instalados; parcial = alguno a medias."""
        parts = [sts[k][1] for k, on in (("ingesta", comp.ingesta), ("anon", comp.anon)) if on and k in sts]
        installed = bool(parts) and all(p["installed"] for p in parts)
        return {"installed": installed, "partial": (not installed) and any(p["installed"] or p["partial"] for p in parts),
                "stack_status": "; ".join(str(p.get("stack_status") or "no existe") for p in parts), "parts": parts}

    # ---- paso 4: ejecución
    def _pg_run(self, f) -> None:
        self.lbl_run_title = self.L(f, "Instalando…", "H1")
        self.lbl_run_title.grid(row=0, column=0, sticky="w")
        self.lbl_run_sub = self.L(f, "", "Muted", wrap=True)
        self.lbl_run_sub.grid(row=1, column=0, sticky="w", pady=(2, 12))
        self.progress = ttk.Progressbar(f, mode="indeterminate", length=400)
        self.progress.grid(row=2, column=0, sticky="we")
        self.log = self._text(f, 14)
        self.log.box.grid(row=3, column=0, sticky="nsew", pady=(14, 0))
        self.lbl_run_err = self.L(f, "", "ErrB", wrap=True)
        self.lbl_run_err.grid(row=4, column=0, sticky="w", pady=(10, 0))
        self.btn_retry = ttk.Button(f, text="Reintentar", command=self._run)
        f.grid_rowconfigure(3, weight=1)

    def write_log(self, msg: str) -> None:
        def _w():
            self.log_lines.append(msg)
            self.log.configure(state="normal")
            self.log.insert("end", msg + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
        self.post(_w)

    def _run(self) -> None:
        uninstall = self.v_mode.get() == "uninstall"
        names, c, sess = self.compute_names(), self.clients, self.sess
        account, toml = self.identity["account"], Path(self.v_toml.get().strip())
        email, cycle = self.v_email.get().strip(), int(self.v_cycle.get().strip())
        toml_text = None
        if not uninstall and self.v_write_toml.get() and self._toml_state() in ("missing", "differs"):
            profile = self.v_profile.get().strip()
            toml_text = core.render_toml((self.repo / "cg3.toml.example").read_text(encoding="utf-8"), project=names.project,
                                         region=self.v_region.get().strip(), profile="" if profile in ("", "default") else profile,
                                         alert_email=email, cycle_minutes=cycle)
        self.run_ok = False
        self.result = None
        self.log_lines.clear()
        self._set_text(self.log, "")
        self.lbl_run_err.configure(text="")
        self.btn_retry.grid_remove()
        self.lbl_run_title.configure(text="Desinstalando…" if uninstall else "Instalando…")
        self.lbl_run_sub.configure(text="No cierre la ventana: puede tardar unos minutos. El avance se muestra abajo.")
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(12)

        comp = self.components()

        def work():
            if uninstall:
                res = wa.components_uninstall(names, c, account, ingesta=comp.ingesta, anon=comp.anon, progress=self.write_log)
            else:
                if toml_text is not None:
                    core.write_toml(toml, toml_text, overwrite=toml.exists())
                    self.write_log(f"cg3.toml escrito en {toml}")
                res = wa.install_components(names, sess, self.repo, comp, alert_email=email, cycle_minutes=cycle, progress=self.write_log)
            return res, wa.components_status(names, c, toml if toml.exists() else None, account, comp)

        def done(r):
            self.progress.stop()
            self.progress.configure(mode="determinate", value=100)
            self.result, self.statuses = r[0], r[1]
            self.summary = self._combine(self.statuses, comp)
            self._items = self._status_items(self.statuses, comp)
            self.run_ok = True
            self.lbl_run_title.configure(text="Desinstalación terminada" if uninstall else "Instalación terminada")
            self.lbl_run_sub.configure(text="Pulse «Ver resultado» para continuar.")
            self._refresh_nav()

        def fail(e):
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self.lbl_run_title.configure(text="No se pudo completar")
            self.lbl_run_sub.configure(text="Puede reintentar (el proceso es idempotente) o volver y cambiar los datos.")
            self.lbl_run_err.configure(text=f"✘ {type(e).__name__}: {e}")
            self.write_log(f"ERROR: {type(e).__name__}: {e}")
            self.btn_retry.grid(row=5, column=0, sticky="w", pady=(6, 0))
            self._refresh_nav()
        self.run_bg(work, done, fail, "Desinstalando…" if uninstall else "Instalando…")

    # ---- paso 5: listo
    def _pg_done(self, f) -> None:
        self.lbl_done_title = self.L(f, "Listo", "H1")
        self.lbl_done_title.grid(row=0, column=0, sticky="w")
        self.lbl_done_sub = self.L(f, "", "Muted", wrap=True)
        self.lbl_done_sub.grid(row=1, column=0, sticky="w", pady=(2, 10))
        self.banner = ttk.Label(f, text="", anchor="w", style="Ok.Banner.TLabel")
        self.banner.grid(row=2, column=0, sticky="we")
        self.fr_chips = ttk.Frame(f, style="Card.TFrame")
        self.fr_chips.grid(row=3, column=0, sticky="we", pady=(10, 0))
        self.tree = ttk.Treeview(f, columns=("estado", "detalle"), height=8, selectmode="none")
        self.tree.heading("#0", text="Componente", anchor="w")
        self.tree.heading("estado", text="Estado")
        self.tree.heading("detalle", text="Detalle", anchor="w")
        self.tree.column("#0", width=470)
        self.tree.column("estado", width=70, anchor="center")
        self.tree.column("detalle", width=240)
        self.tree.tag_configure("ok", foreground=OK)
        self.tree.tag_configure("bad", foreground=ERR)
        self.tree.tag_configure("info", foreground=MUTED)
        self.tree.tag_configure("group", font=self.f_bold)
        self.fr_next = ttk.Frame(f, style="Card.TFrame")
        self.fr_next.grid(row=4, column=0, sticky="nwe", pady=(10, 0))
        self.fr_next.grid_columnconfigure(0, weight=1)
        self.buckets_text = self._text(f, 12)
        bar = ttk.Frame(f, style="Card.TFrame")
        bar.grid(row=6, column=0, sticky="we", pady=(12, 0))
        self.btn_restart = ttk.Button(bar, text="Empezar de nuevo", command=self.restart)
        self.btn_restart.pack(side="left")
        self.btn_detail = ttk.Button(bar, text="Ver detalle", command=self._toggle_detail)
        self.btn_detail.pack(side="left", padx=8)
        self.btn_buckets = ttk.Button(bar, text="Copiar nombres de los buckets")
        self.show_detail = False
        f.grid_rowconfigure(5, weight=1)

    def _status_items(self, sts: dict, comp: wa.Components) -> list:
        """Items de todos los componentes elegidos; con ambos, el grupo lleva el nombre del componente."""
        keys = [k for k, on in (("ingesta", comp.ingesta), ("anon", comp.anon)) if on and k in sts]
        out = []
        for k in keys:
            for it in sts[k][0]:
                if len(keys) > 1:
                    it = core.Item(("Ingesta · " if k == "ingesta" else "Anonimización · ") + it.group, it.label, it.ok, it.detail)
                out.append(it)
        return out

    def _toggle_detail(self) -> None:
        self.show_detail = not self.show_detail
        if self.show_detail:
            self.fr_next.grid_remove()
            self.tree.grid(row=4, column=0, rowspan=2, sticky="nsew", pady=(10, 0))
            self.btn_detail.configure(text="Ocultar detalle")
        else:
            self.tree.grid_remove()
            self.fr_next.grid()
            self.btn_detail.configure(text="Ver detalle")

    def _render_chips(self, items) -> None:
        for w in self.fr_chips.winfo_children():
            w.destroy()
        groups: dict[str, list[bool]] = {}
        for it in items:
            if not it.group.endswith("Jobs"):
                groups.setdefault(it.group, []).append(bool(it.ok))
        both = any(g.startswith("Ingesta · ") for g in groups) and any(g.startswith("Anonimización · ") for g in groups)
        if both:        # con dos componentes: un chip por componente y, aparte, los grupos que fallan (el detalle está en «Ver detalle»)
            chips: list[tuple[str, list[bool]]] = []
            for comp in ("Ingesta", "Anonimización"):
                oks = [o for g, v in groups.items() if g.startswith(comp + " · ") for o in v]
                chips.append((comp, oks))
                chips += [(g, v) for g, v in groups.items() if g.startswith(comp + " · ") and not all(v)]
            groups = dict(chips)
        rows: list[ttk.Frame] = []
        for i, (g, oks) in enumerate(groups.items()):
            if i % 4 == 0:
                rows.append(ttk.Frame(self.fr_chips, style="Card.TFrame"))
                rows[-1].pack(anchor="w", pady=3)
            good = all(oks)
            ttk.Label(rows[-1], text=f"{'✔' if good else '✘'} {g} {sum(oks)}/{len(oks)}",
                      style=f"{'Ok' if good else 'Err'}.Chip.TLabel").pack(side="left", padx=(0, 8))

    def render_status(self, items, summary) -> None:
        self.summary = summary
        self.tree.delete(*self.tree.get_children())
        groups: dict[str, str] = {}
        for it in items:
            if it.group not in groups:
                groups[it.group] = self.tree.insert("", "end", text=it.group, open=True, tags=("group",))
            mark, tag = ("✔", "ok") if it.ok else (("…", "info") if it.ok is None else ("✘", "bad"))
            self.tree.insert(groups[it.group], "end", text=it.label, values=(mark, it.detail), tags=(tag,))
        if summary["installed"]:
            self.banner.configure(text="✔ Proyecto instalado: todos los componentes existen", style="Ok.Banner.TLabel")
        elif summary["partial"]:
            self.banner.configure(text=f"⚠ Instalación parcial o en curso (estado del stack: {summary.get('stack_status') or 'no existe'})",
                                  style="Warn.Banner.TLabel")
        else:
            self.banner.configure(text="✘ El proyecto no está instalado", style="Err.Banner.TLabel")

    def _done_enter(self) -> None:
        uninstall = self.v_mode.get() == "uninstall"
        for w in self.fr_next.winfo_children():
            w.destroy()
        self.buckets_text.box.grid_remove()
        self.btn_buckets.pack_forget()
        self.tree.grid_remove()
        self.show_detail = False
        self.btn_detail.configure(text="Ver detalle")
        self.render_status(self._items, self.summary)
        comp = self.components()
        res = self.result or {}
        if uninstall:
            ing, an = res.get("ingesta", {}), res.get("anonimizacion", {})
            pend = ing.get("buckets_pending", [])
            parts = [self.statuses[k][1] for k, on in (("ingesta", comp.ingesta), ("anon", comp.anon)) if on and k in self.statuses]
            clean = not any(p.get("installed") for p in parts)
            self.lbl_done_title.configure(text="Desinstalación terminada" if clean else "Desinstalación incompleta")
            self.lbl_done_sub.configure(text="Se eliminaron los stacks y los jobs de Glue. Los buckets, los secretos de llave y las CMK NO se borran.")
            self.btn_detail.pack_forget()
            self.fr_chips.grid_remove()
            self.fr_next.grid_remove()
            self.banner.configure(text="✔ Desinstalación terminada" if clean else "⚠ Quedan componentes: revise el registro",
                                  style="Ok.Banner.TLabel" if clean else "Warn.Banner.TLabel")
            self.buckets_text.box.grid(row=4, column=0, rowspan=2, sticky="nsew", pady=(10, 0))
            text = []
            if pend:
                text.append(core.manual_bucket_instructions(pend))
            if an:
                text.append(wa.manual_anon_instructions({"buckets": an.get("buckets_pending", []), "secrets": an.get("secrets_pending", []),
                                                         "kms_keys": an.get("kms_keys_pending", [])}))
            self._set_text(self.buckets_text, "\n\n".join(text) if text else "No quedan buckets de este proyecto.")
            names_to_copy = [b["name"] for b in pend] + [b["name"] for b in an.get("buckets_pending", [])]
            if names_to_copy:
                self.btn_buckets.configure(command=lambda: self._copy("\n".join(names_to_copy), self.btn_buckets))
                self.btn_buckets.pack(side="left")
            self.write_log("Pendientes de eliminar manualmente: " + ", ".join(names_to_copy))
        else:
            n = self.compute_names()
            self.lbl_done_title.configure(text="Instalación completada" if self.summary["installed"] else "Instalación incompleta")
            self.lbl_done_sub.configure(text="Siguientes pasos. Ejecute estos comandos desde la carpeta donde está su cg3.toml.")
            self.btn_detail.pack(side="left", padx=8, after=self.btn_restart)
            self.fr_chips.grid()
            self._render_chips(self._items)
            self.fr_next.grid()
            i = 1
            self.L(self.fr_next, "Siguientes pasos", "H2").grid(row=0, column=0, sticky="w")
            compact = comp.ingesta and comp.anon
            if comp.ingesta:
                self._cmd_row(self.fr_next, i, "Abrir el configurador de ingestas (asistente web)", "cg3 ui", compact)
                self._cmd_row(self.fr_next, i + 1, "Ver el estado de las ingestas", f"cg3 status --env {n.env}", compact)
                i += 2
            if comp.anon:
                key = res.get("anonimizacion", {}).get("llave", {})
                if key.get("estado") == "omitida":
                    self._cmd_row(self.fr_next, i, "Falta la llave (su rol no pudo crearla): pídale a quien custodia las llaves", key["comando"], compact)
                    i += 1
                self._cmd_row(self.fr_next, i, "Definir la primera anonimización (desde una ingesta o una muestra)",
                              f"cg3 anon init <nombre> --from-ingesta ingestas/<tabla>.yaml --env {n.env} --out anonimizaciones/", compact)
                self._cmd_row(self.fr_next, i + 1, "Ver las versiones de llave (nunca los valores)", f"cg3 anon keys status --env {n.env}", compact)
                i += 2

    def restart(self) -> None:
        self.v_confirm_account.set(False)
        self.v_typed.set("")
        self.run_ok = False
        self._goto(P_CONN)

    # ------------------------------------------------------------------ navegación
    def _default_session(self, profile: str, region: str):
        sess = aws.session(profile or None, region or None)
        return sess, core.make_clients(sess)

    def post(self, fn) -> None:
        self._q.put(fn)

    def _poll(self) -> None:
        try:
            while True:
                self._q.get_nowait()()
        except queue.Empty:
            pass
        self._poll_id = self.after(100, self._poll)

    def run_bg(self, work, done=None, fail=None, busy_msg: str = "") -> None:
        if self.busy:
            return
        self.busy = True
        self._refresh_nav()
        if busy_msg:
            self.write_log(busy_msg)

        def target():
            try:
                res, exc = work(), None
            except Exception as e:      # los errores se muestran en el propio paso (nunca en un cuadro modal)
                res, exc = None, e

            def finish():
                self.busy = False
                if exc is not None:
                    self.write_log(f"ERROR: {type(exc).__name__}: {exc}")
                    if fail:
                        fail(exc)
                elif done:
                    done(res)
                self._refresh_nav()
            self.post(finish)
        threading.Thread(target=target, daemon=True).start()
        if self.page == P_CONN:
            self.btn_connect.configure(text="Verificando…")

    def _can_next(self) -> bool:
        if self.busy:
            return False
        if self.page == P_CONN:
            return bool(self.identity) and (self.perm["state"] != "denied" or self.v_force.get())
        if self.page == P_PROJ:
            return not self._project_errs
        if self.page == P_REVIEW:
            if self.v_mode.get() == "uninstall":
                return self.plan is not None and self.v_typed.get() == self.compute_names().project
            denied = bool(self.anon_perm and self.anon_perm["state"] == "denied")
            return (self.summary is not None and self.v_confirm_account.get() and not self.problems
                    and (not denied or self.v_force_perm.get()))
        if self.page == P_RUN:
            return self.run_ok
        return True

    def _refresh_nav(self) -> None:
        if not hasattr(self, "btn_next"):
            return
        uninstall = self.v_mode.get() == "uninstall"
        go = "FootPrimary.TButton"
        label, style = {P_CONN: ("Siguiente  ›", go), P_PROJ: ("Siguiente  ›", go),
                        P_REVIEW: (("Desinstalar", "FootDanger.TButton") if uninstall else ("Instalar", go)),
                        P_RUN: ("Ver resultado  ›", go), P_DONE: ("Cerrar", go)}[self.page]
        self.btn_next.configure(text=label, style=style, state="normal" if self._can_next() else "disabled")
        can_prev = self.page in (P_PROJ, P_REVIEW, P_RUN) and not self.busy and not (self.page == P_RUN and self.run_ok)
        self.btn_prev.configure(state="normal" if can_prev else "disabled")
        self.btn_cancel.configure(state="normal")
        if self.page == P_DONE:
            self.btn_cancel.pack_forget()
            self.btn_prev.pack_forget()
        else:
            if not self.btn_cancel.winfo_manager():
                self.btn_cancel.pack(side="left")
            if not self.btn_prev.winfo_manager():
                self.btn_prev.pack(side="right", padx=10)
        self.btn_connect.configure(state="disabled" if self.busy else "normal", text="Conectar y verificar" if not self.identity else "Verificar de nuevo")
        if self.identity:
            self.lbl_head_right.configure(text=f"{self.identity['account']} · {self.clients.region}")
        else:
            self.lbl_head_right.configure(text="Sin conexión")

    def _goto(self, i: int) -> None:
        self.page = i
        self.pages[i].tkraise()
        self._draw_stepper()
        if i == P_PROJ:
            self._project_changed()
            self.ent_project.focus_set()
        elif i == P_REVIEW:
            self._review_enter()
        elif i == P_RUN:
            self._run()
        elif i == P_DONE:
            self._done_enter()
        self._refresh_nav()

    def next(self) -> None:
        if not self._can_next():
            return
        if self.page == P_DONE:
            self._quit()
        else:
            self._goto(self.page + 1)

    def prev(self) -> None:
        if self.page in (P_PROJ, P_REVIEW, P_RUN) and not self.busy:
            self._goto(self.page - 1)

    def _on_return(self, e) -> None:
        if self.page == P_CONN and not self.busy:
            (self.next if self.identity else self.connect)()
        elif self.page == P_PROJ:
            self.next()

    def _quit(self) -> None:
        if self.busy:
            from tkinter import messagebox
            if not messagebox.askyesno("cg3", "Hay una operación en curso en AWS. Si cierra ahora puede quedar a medias "
                                       "(se puede repetir). ¿Cerrar de todos modos?"):
                return
        self.destroy()


def main(repo: Path | None = None) -> int:
    Wizard(repo).mainloop()
    return 0
