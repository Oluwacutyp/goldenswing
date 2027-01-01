import ast, contextlib, importlib.util, io, sys, types, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
CLIS = ["fx_pairs_replay","fib_ext_replay","composition_replay",
        "validate_candle_confirm","validate_new_playbooks",
        "sweep_reclaim_replay"]
STUB_ROOTS = ("goldenswing","numpy","pandas","owner_method_replay")
def load(name):
    saved={k:v for k,v in sys.modules.items()
           if k.split(".")[0] in STUB_ROOTS}
    tree=ast.parse((ROOT/"scripts"/(name+".py")).read_text())
    for node in ast.walk(tree):
        mods=[]
        if isinstance(node,ast.ImportFrom) and node.module:
            mods=[(node.module,[a.name for a in node.names])]
        elif isinstance(node,ast.Import):
            mods=[(a.name,[]) for a in node.names]
        for mod,names in mods:
            if mod.split(".")[0] not in STUB_ROOTS:
                continue
            parts=mod.split(".")
            for i in range(1,len(parts)+1):
                n=".".join(parts[:i])
                if n not in sys.modules:
                    m=types.ModuleType(n); m.__path__=[]
                    sys.modules[n]=m
            for a in names:
                if not hasattr(sys.modules[mod],a):
                    setattr(sys.modules[mod],a,
                            () if a.isupper() else
                            type(a,(),{}) if a[:1].isupper() else
                            lambda *x,**k:{})
    spec=importlib.util.spec_from_file_location(
        name+"_cli2",ROOT/"scripts"/(name+".py"))
    mod=importlib.util.module_from_spec(spec)
    try: spec.loader.exec_module(mod)
    finally:
        for k in [k for k in sys.modules
                  if k.split(".")[0] in STUB_ROOTS]:
            if k in saved: sys.modules[k]=saved[k]
            else: del sys.modules[k]
    return mod
def run(mod,argv):
    out,err=io.StringIO(),io.StringIO()
    try:
        with contextlib.redirect_stdout(out), \
             contextlib.redirect_stderr(err):
            rc=mod.main(argv)
    except SystemExit as e: rc=e.code
    except Exception as e: rc=f"crash:{type(e).__name__}"
    return rc,out.getvalue()+err.getvalue()
class Replay2CliHostile(unittest.TestCase):
    def test_each(self):
        for name in CLIS:
            mod=load(name)
            for argv in (["--help","junksecret"],["--bogussecret"],
                         [123],["-xsecret"],["--help","--help"],
                         ["--out","a","--out","b"]):
                rc,text=run(mod,argv)
                self.assertEqual(rc,2,(name,argv,rc,text[:200]))
                self.assertNotIn("secret",text,(name,argv))
                self.assertIn("bad_input",text,(name,argv))
if __name__=="__main__": unittest.main()
