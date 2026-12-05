"""Esquinas redondeadas del asistente de instalación, con los radios y el lenguaje visual de la UI web (docs/12 §6).

Tk no dibuja esquinas redondeadas: cada elemento usa una imagen generada aquí (sin archivos ni librerías) que ttk repite para
estirarla, dejando fijas las esquinas. Fuera de la curva la imagen lleva el color de lo que hay detrás, por eso los botones tienen un
estilo por contexto: sobre la tarjeta (`TButton`), sobre el pie de la ventana (`Foot*`) y sobre un panel suave (`Soft.TButton`)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

R_CARD, R_BUTTON, R_PANEL, R_INPUT, R_PILL = 12, 10, 10, 8, 12     # los de app.css: --radius, .btn, .alert, input, .pill
_SAMPLES = (0.125, 0.375, 0.625, 0.875)                           # suavizado: 16 muestras por píxel de la esquina


def _mix(colors: list[str]) -> str:
    return "#" + "".join(f"{round(sum(int(c[i:i + 2], 16) for c in colors) / len(colors)):02x}" for i in (1, 3, 5))


def rounded_image(master, radius: int, fill: str, border: str, outside: str, width: int, height: int, line: int = 1) -> tk.PhotoImage:
    """Rectángulo de `width` × `height` con esquinas de `radius`, borde de `line` píxeles y `outside` fuera de la curva."""
    img = tk.PhotoImage(master=master, width=width, height=height)
    img.put(border, to=(0, 0, width, height))
    img.put(fill, to=(line, line, width - line, height - line))
    for px in range(radius):
        for py in range(radius):
            colors = []
            for dx in _SAMPLES:
                for dy in _SAMPLES:
                    d = ((radius - px - dx) ** 2 + (radius - py - dy) ** 2) ** 0.5
                    colors.append(outside if d > radius else (border if d > radius - line else fill))
            color = _mix(colors)
            for x in (px, width - 1 - px):                           # las cuatro esquinas son simétricas
                for y in (py, height - 1 - py):
                    img.put(color, (x, y))
    return img


def _chevron(master, color: str, background: str) -> tk.PhotoImage:
    """Flecha «⌄» de la lista desplegable."""
    width, height = 24, 16
    img = tk.PhotoImage(master=master, width=width, height=height)
    img.put(background, to=(0, 0, width, height))
    points = [(6.5, 5.5), (11.0, 10.0), (15.5, 5.5)]
    for px in range(width):
        for py in range(height):
            colors = []
            for dx in _SAMPLES:
                for dy in _SAMPLES:
                    x, y, hit = px + dx, py + dy, False
                    for (ax, ay), (bx, by) in zip(points, points[1:]):
                        k = max(0.0, min(1.0, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)))
                        hit = hit or (x - ax - k * (bx - ax)) ** 2 + (y - ay - k * (by - ay)) ** 2 <= 1.0
                    colors.append(color if hit else background)
            img.put(_mix(colors), (px, py))
    return img


class Rounded:
    """Crea los elementos y estilos redondeados. Hay que conservar el objeto: guarda las imágenes que usa Tk."""

    def __init__(self, master, style: ttk.Style, palette: dict[str, str]):
        self.master, self.st, self.c = master, style, palette
        self.images: dict[str, dict[str, tk.PhotoImage]] = {}
        self._buttons()
        self._inputs()
        self._containers()
        self._labels()

    def _element(self, name: str, radius: int, outside: str, base: tuple, states: tuple = (), size: tuple[int, int] | None = None,
                 padding: int = 0) -> None:
        """`base` y cada estado: (relleno, borde[, grosor]). `states`: ((estado, …), (relleno, borde[, grosor])) por prioridad."""
        width, height = size or (2 * radius + 28, 2 * radius + 4)
        make = lambda spec: rounded_image(self.master, radius, spec[0], spec[1], outside, width, height, *spec[2:])   # noqa: E731
        self.images[name] = {"": make(base), **{"+".join(s): make(spec) for s, spec in states}}
        self.st.element_create(name, "image", self.images[name][""], *[(*s, self.images[name]["+".join(s)]) for s, _ in states],
                               border=radius, padding=padding, sticky="nsew",
                               width=2 * radius + 4, height=2 * radius + 4)    # tamaño mínimo: el de las esquinas, no el de la imagen

    def _buttons(self) -> None:
        c = self.c
        backgrounds = {"card": c["surf"], "foot": c["bg"], "soft": c["surf2"]}
        for where, back in backgrounds.items():
            focus = c["cyan"]
            kinds = {   # secundario como `.btn--secondary`: transparente, borde y texto azules
                "secondary": ((back, c["blue"]), ((("disabled",), (back, c["border"])), (("focus",), (back, focus, 2)),
                                                  (("active",), (c["surf2"] if where != "soft" else c["surf"], c["blue_dark"])))),
                "primary": ((c["blue"], c["blue"]), ((("disabled",), (c["disabled"], c["disabled"])), (("focus",), (c["blue"], focus, 2)),
                                                     (("active",), (c["blue_dark"], c["blue_dark"])))),
                "danger": ((c["err"], c["err"]), ((("disabled",), (c["danger_off"], c["danger_off"])), (("focus",), (c["err"], focus, 2)),
                                                  (("active",), (c["danger_dark"], c["danger_dark"])))),
            }
            for kind, (base, states) in kinds.items():
                self._element(f"Cg3.{kind}.{where}", R_BUTTON, back, base, states, padding=1)
        for style, element in (("TButton", "Cg3.secondary.card"), ("Primary.TButton", "Cg3.primary.card"),
                               ("Foot.TButton", "Cg3.secondary.foot"), ("FootPrimary.TButton", "Cg3.primary.foot"),
                               ("FootDanger.TButton", "Cg3.danger.foot"), ("Soft.TButton", "Cg3.secondary.soft")):
            self.st.layout(style, [(element, {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})])

    def _inputs(self) -> None:
        c = self.c
        self._element("Cg3.field", R_INPUT, c["surf"], (c["surf"], c["border"]),
                      ((("disabled",), (c["surf2"], c["border"])), (("focus",), (c["surf"], c["cyan"], 2)), (("hover",), (c["surf"], c["blue"]))),
                      padding=1)
        arrows = {"": _chevron(self.master, c["blue"], c["surf"]), "disabled": _chevron(self.master, c["disabled"], c["surf"])}
        self.images["Cg3.arrow"] = arrows
        self.st.element_create("Cg3.arrow", "image", arrows[""], ("disabled", arrows["disabled"]), sticky="")
        self.st.layout("TEntry", [("Cg3.field", {"sticky": "nswe", "children": [
            ("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})]})])
        self.st.layout("TCombobox", [("Cg3.field", {"sticky": "nswe", "children": [
            ("Cg3.arrow", {"side": "right", "sticky": ""}),
            ("Combobox.padding", {"sticky": "nswe", "children": [("Combobox.textarea", {"sticky": "nswe"})]})]})])

    def _containers(self) -> None:
        c = self.c
        big = lambda r: (2 * r + 192, 2 * r + 96)          # noqa: E731  imagen amplia: menos repeticiones al estirar cajas grandes
        self._element("Cg3.card", R_CARD, c["bg"], (c["surf"], c["border"]), size=big(R_CARD))
        self._element("Cg3.panel", R_PANEL, c["surf"], (c["surf2"], c["border"]), size=big(R_PANEL))
        self._element("Cg3.table", R_INPUT, c["surf"], (c["surf"], c["border"]), size=big(R_INPUT), padding=4)
        self.st.layout("Rounded.TFrame", [("Cg3.card", {"sticky": "nswe"})])
        self.st.layout("Panel.TFrame", [("Cg3.panel", {"sticky": "nswe"})])
        self.st.layout("Treeview", [("Cg3.table", {"sticky": "nswe", "children": [
            ("Treeview.padding", {"sticky": "nswe", "children": [("Treeview.treearea", {"sticky": "nswe"})]})]})])

    def _label_style(self, style: str, element: str) -> None:
        self.st.layout(style, [(element, {"sticky": "nswe", "children": [
            ("Label.padding", {"sticky": "nswe", "children": [("Label.label", {"sticky": "nswe"})]})]})])

    def _labels(self) -> None:
        c = self.c
        for style, where in (("Cmd.TLabel", "surf"), ("SoftCmd.TLabel", "surf2")):       # comandos como `.cmd`: fondo azul marino
            element = f"Cg3.cmd.{where}"
            self._element(element, R_INPUT, c[where], (c["navy"], c["navy"]))
            self._label_style(style, element)
        for tone in ("ok", "warn", "err"):
            fill = c[f"{tone}_bg"]
            for kind, radius in (("Banner", R_PANEL), ("Chip", R_PILL)):
                element = f"Cg3.{kind.lower()}.{tone}"
                self._element(element, radius, c["surf"], (fill, fill))
                self._label_style(f"{tone.title()}.{kind}.TLabel", element)
