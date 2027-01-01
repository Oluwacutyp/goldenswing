import ast, contextlib, importlib.util, io, sys, types, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
CLIS = [("terminal_snapshot",
         ["--symbol","X","--out","a","--out","b"],["--sym","X"]),
        ("terminal_snapshot_runbook",
         ["--out","a","--out","b"],["--runb"]),
        ("terminal_rebind_proof",
         ["--old-bundle","a","--new-bundle","b",
          "--rebound-at","x","--out","a","--out","b"],
         ["--old","a"])]
def load(name):
    saved={k:v for k,v in sys.modules.items() if k=="goldenswing" or k.startswith("goldenswing.")}
    tree=ast.parse((ROOT/"scripts"/(name+".py")).read_text())
    for node in ast.walk(tree):
        if isinstance(node,ast.ImportFrom) and node.module and node.module.startswith("goldenswing"):
            parts=node.module.split(".")
            for i in range(1,len(parts)+1):
                n=".".join(parts[:i])
                if n not in sys.modules:
                    m=types.ModuleType(n); m.__path__=[]; sys.modules[n]=m
            for a in node.names:
                if not hasattr(sys.modules[node.module],a.name):
                    setattr(sys.modules[node.module],a.name,() if a.name.isupper() else lambda *x,**k:{})
    spec=importlib.util.spec_from_file_location(name+"_cli",ROOT/"scripts"/(name+".py"))
    mod=importlib.util.module_from_spec(spec)
    try: spec.loader.exec_module(mod)
    finally:
        for k in [k for k in sys.modules if k=="goldenswing" or k.startswith("goldenswing.")]:
            if k in saved: sys.modules[k]=saved[k]
            else: del sys.modules[k]
    return mod
def run(mod,argv):
    out,err=io.StringIO(),io.StringIO()
    try:
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            rc=mod.main(argv)
    except SystemExit as e: rc=e.code
    return rc,out.getvalue()+err.getvalue()
class TerminalSnapshotCliHostile(unittest.TestCase):
    def test_each(self):
        for name,dup,abbrev in CLIS:
            mod=load(name)
            for argv in (["--help","junksecret"],
                         ["--bogussecret"],[123],dup,abbrev):
                rc,text=run(mod,argv)
                self.assertEqual(rc,2,(name,argv,rc))
                self.assertNotIn("secret",text,(name,argv))
                self.assertIn("bad_input",text,(name,argv))
if __name__=="__main__": unittest.main()
