import ast, contextlib, importlib.util, io, sys, types, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
CLIS = ["forecast","forecast_horizons","validate_forecast",
        "forecast_export_verify","forecast_readiness",
        "live_runner"]
SIBLINGS = ["remeasure_m1bos","overlap_semantics",
            "replay_basis_registry","replay_checkpoint",
            "family_binding_probe","funnel_seam_replay"]
STUB_ROOTS = ("goldenswing","numpy","pandas","sklearn","scipy")
def load(name):
    saved={k:v for k,v in sys.modules.items()
           if k.split(".")[0] in STUB_ROOTS}
    nodes=[]
    for _n in [name]+SIBLINGS:
        _p=ROOT/"scripts"/(_n+".py")
        if _p.exists():
            nodes+=list(ast.walk(ast.parse(_p.read_text())))
    for node in nodes:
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
                            Path(".") if a in
                            ("REPO_ROOT","DATA_DIR") else
                            () if a.isupper() else
                            type(a,(),{}) if a[:1].isupper() else
                            types.ModuleType(a)
                            if a in ("charts",) else
                            lambda *x,**k:{})
    if "goldenswing" in sys.modules and hasattr(
            sys.modules["goldenswing"],"charts"):
        _c=sys.modules["goldenswing"].charts
        if not hasattr(_c,"ForecastNote"):
            _c.ForecastNote=type("ForecastNote",(),{})
    for _m,_attrs in (("pandas",("DataFrame","Series","DateOffset","Timestamp","Timedelta","DatetimeIndex")),
                      ("numpy",("bool_","ndarray","float64","int64"))):
        if _m in sys.modules:
            for _a in _attrs:
                if not hasattr(sys.modules[_m],_a):
                    setattr(sys.modules[_m],_a,type(_a,(),{
                        "__init__":lambda self,*x,**k:None}))
    # test_fvg_limit_parity: ab.DEFAULT_CSV read at main()
    if "test_fvg_entry_ab" in sys.modules:
        sys.modules["test_fvg_entry_ab"].DEFAULT_CSV = Path("x.csv")
    if str(ROOT/"scripts") not in sys.path:
        sys.path.insert(0,str(ROOT/"scripts"))
    spec=importlib.util.spec_from_file_location(
        name+"_cli21",ROOT/"scripts"/(name+".py"))
    mod=importlib.util.module_from_spec(spec)
    try: spec.loader.exec_module(mod)
    finally:
        for k in [k for k in sys.modules
                  if k.split(".")[0] in STUB_ROOTS]:
            if k in saved: sys.modules[k]=saved[k]
            else: del sys.modules[k]
    return mod
def run(name,mod,argv):
    out,err=io.StringIO(),io.StringIO()
    try:
        with contextlib.redirect_stdout(out), \
             contextlib.redirect_stderr(err):
            rc=(mod.main(argv=argv)
                if name=="command_latency_demo"
                else mod.main(argv))
    except SystemExit as e: rc=e.code
    except Exception as e: rc=f"crash:{type(e).__name__}"
    return rc,out.getvalue()+err.getvalue()
class ForecastCliHostile(unittest.TestCase):
    def test_each(self):
        for name in CLIS:
            mod=load(name)
            rc,text=run(name,mod,["--help"])
            # live_runner delegates help to the runner stub
            self.assertIn(rc,(0,1),(name,rc,text[:300]))
            for argv in (["--help","junkzzsecretzz"],["--boguszzsecretzz"],
                         [123],["-xzzsecretzz"],["--help","--help"],
                         "--helpzzsecretzz",123,["zzsecretzz"]):
                rc,text=run(name,mod,argv)
                self.assertEqual(rc,2,(name,argv,rc,text[:300]))
                self.assertNotIn("zzsecretzz",text,(name,argv,text[:300]))
    def test_entry_approach(self):
        mod=load("entry_approach")
        rc,text=run("entry_approach",mod,["prog","--help"])
        self.assertEqual(rc,0,(rc,text[:300]))
        for argv in (["prog","--help","junkzzsecretzz"],
                     ["prog","somedir","zzsecretzz"],["prog",123],
                     123,"prog",["prog"],["prog","-xzzsecretzz"],
                     ["prog","somedir","dup","dup"]):
            rc,text=run("entry_approach",mod,argv)
            self.assertEqual(rc,2,(argv,rc,text[:300]))
            self.assertNotIn("zzsecretzz",text,(argv,text[:300]))
if __name__=="__main__": unittest.main()
