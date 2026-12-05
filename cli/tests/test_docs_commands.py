"""Los comandos `cg3 …` que escriben las guías (README, docs/15 y docs/16) deben ser válidos para el CLI: existir el subcomando y todas sus
opciones. Se ejecuta el analizador de argumentos real con los manejadores sustituidos (no se ejecuta nada)."""
import contextlib
import io
import re
import shlex
import unittest
from pathlib import Path
from unittest import mock

from cg3 import anoncli, cli

ROOT = Path(__file__).resolve().parents[2]
DOCS = ["README.md", "docs/15-guia-administrador.md", "docs/16-guia-data-engineer.md", "docs/17-normalizacion-y-plantillas.md"]


def bash_commands(path: Path) -> list[tuple[int, str]]:
    """(línea, comando `cg3 …`) de los bloques ```bash del documento, con las continuaciones `\\` unidas y sin comentarios."""
    out, in_block, buf, start = [], False, "", 0
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("```"):
            in_block = line.strip() in ("```bash", "```sh")
            buf = ""
            continue
        if not in_block:
            continue
        if not buf:
            start = n
        buf += line.rstrip("\\ ").strip() + " " if line.rstrip().endswith("\\") else line + "\n"
        if line.rstrip().endswith("\\"):
            continue
        for part in re.split(r"\s*(?:&&|;)\s*", buf.replace("\n", " ")):
            part = re.sub(r"\s+", " ", re.sub(r"\s#.*$", "", part)).strip()
            if part.startswith("cg3 "):
                out.append((start, part))
        buf = ""
    return out


def normalize(cmd: str) -> list[str]:
    cmd = re.sub(r"\[[^\]]*\]", "", cmd)                       # opciones entre [corchetes] son opcionales en la documentación
    cmd = re.sub(r"<[^>]+>", "x", cmd).replace("…", "x")      # <tabla>, <version_id>… → un valor cualquiera
    return shlex.split(cmd)[1:]


class DocCommandsTest(unittest.TestCase):
    def test_every_documented_cg3_command_parses(self):
        patches = [mock.patch.object(m, name, lambda a: 0) for m in (cli, anoncli) for name in dir(m) if name.startswith("cmd_")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        checked, bad = 0, []
        for doc in DOCS:
            for line, cmd in bash_commands(ROOT / doc):
                argv = normalize(cmd)
                err = io.StringIO()
                try:
                    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                        rc = cli.main(argv)
                    if rc != 0:
                        bad.append(f"{doc}:{line}: `{cmd}` → código {rc}")
                except SystemExit as e:
                    if e.code not in (0, None):
                        bad.append(f"{doc}:{line}: `{cmd}` → {err.getvalue().strip().splitlines()[-1:]}")
                except Exception as e:                          # argparse con parser personalizado lanza ArgumentError
                    bad.append(f"{doc}:{line}: `{cmd}` → {type(e).__name__}: {e}")
                checked += 1
        self.assertGreaterEqual(checked, 35, "se esperaban decenas de comandos documentados")
        self.assertEqual(bad, [], "comandos de las guías que el CLI no acepta")

    def test_the_check_really_rejects_unknown_commands_and_options(self):
        patches = [mock.patch.object(m, name, lambda a: 0) for m in (cli, anoncli) for name in dir(m) if name.startswith("cmd_")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for bad in (["deploy", "x.yaml", "--no-existe"], ["bootstrapp", "--env", "dev"], ["anon", "keys", "borrar", "--env", "dev"],
                    ["rollback", "t", "--env", "dev"]):                                   # rollback exige --version
            with self.subTest(bad), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises((SystemExit, Exception)):
                    cli.main(bad)

    def test_the_extractor_handles_continuations_comments_and_chains(self):
        p = Path(self.id() + ".md")
        text = "```bash\ncg3 validate a.yaml --env dev \\\n    --sample m.csv   # comentario\ncg3 plan b.yaml && cg3 deploy b.yaml --yes\naws s3 ls\n```\ncg3 fuera --x\n"
        with mock.patch.object(Path, "read_text", return_value=text):
            got = [c for _, c in bash_commands(p)]
        self.assertEqual(got, ["cg3 validate a.yaml --env dev --sample m.csv", "cg3 plan b.yaml", "cg3 deploy b.yaml --yes"])


if __name__ == "__main__":
    unittest.main()
