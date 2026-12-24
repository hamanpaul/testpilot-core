import re
import click
_T = re.compile(r"\[/?(?:bold|dim|red|green|yellow|cyan|magenta|blue|white| )+\]|\[/\]")
class Table:
    def __init__(self, title="", **kw): self.title, self.cols, self.rows = title, [], []
    def add_column(self, name="", **kw): self.cols.append(str(name))
    def add_row(self, *c, **kw): self.rows.append([_T.sub("", str(x)) for x in c])
    def __str__(self): return "\n".join([self.title, "  ".join(self.cols)] + ["  ".join(r) for r in self.rows])
class Console:
    def __init__(self, **kw): self.kw = kw
    def print(self, *a, **kw): click.echo(_T.sub("", " ".join(str(x) for x in a)), err=bool(self.kw.get("stderr")))
