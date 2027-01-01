import ast,importlib.util,sys,unittest,io,contextlib,types,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
STUB=("goldenswing","numpy","pandas","sklearn","scipy")
WRAPPERS=["backtest","backtest2","backtest3","backtest35","backtest4","backtest5","backtest_aoc"]
CLIS=WRAPPERS+["experiment_costgate","experiment_salvage","backtest_mt5_full","backtest_range_zones","hierarchy2_variants","indicator_variants","indicator2_variants","ob_breaker_hold","owner_method_variants","owner_shape_replay","paper_live_exness"]
def _stubval(a):
 if a.isupper():
  if re.search(r"(DIR|PATH|FILE|ROOT)$",a): return Path(".")
  if re.search(r"BALANCE|LEVERAGE|LOT|SPREAD|COMMISSION|PRICE|RATE|PCT|OZ|COST|FEE|MARGIN|EQUITY|CAPITAL|THRESHOLD|MULT|FACTOR|SIZE|AMOUNT|VALUE|LEVEL|WINDOW|PERIOD|COUNT|MAX|MIN|LIMIT|DAYS|BARS|SECONDS|MINUTES|HOURS",a): return 1.0
  return ()
 if a[:1].isupper(): return type(a,(),{"__init__":lambda s,*x,**k:None})
 return lambda *x,**k:{}
_ALL_NODES=[]
for _p in (ROOT/"scripts").glob("*.py"):
 try: _ALL_NODES+=list(ast.walk(ast.parse(_p.read_text())))
 except SyntaxError: pass
def load(name):
 # Stub roots only (goldenswing/numpy/pandas/sklearn/scipy),
 # scanned across all scripts: sibling spec-loads
 # (range_zones -> backtest_full_engine) import stub
 # submodules the seam loader never saw (hostile25).
 for node in _ALL_NODES:
  pairs=[]
  if isinstance(node,ast.ImportFrom) and node.module: pairs=[(node.module,[a.name for a in node.names])]
  elif isinstance(node,ast.Import): pairs=[(a.name,[]) for a in node.names]
  for mod,names in pairs:
   if mod.split(".")[0] not in STUB: continue
   parts=mod.split(".")
   for i in range(1,len(parts)+1):
    n=".".join(parts[:i])
    if n not in sys.modules:
     m=types.ModuleType(n); m.__path__=[]; sys.modules[n]=m
    if i>1: setattr(sys.modules[".".join(parts[:i-1])],parts[i-1],sys.modules[n])
   for a in names:
    if not hasattr(sys.modules[mod],a):
     if a in ("ob_definitions","charts"):
      sub=types.ModuleType(mod+"."+a); sub.__path__=[]
      sys.modules.setdefault(mod+"."+a,sub); setattr(sys.modules[mod],a,sys.modules[mod+"."+a])
     else: setattr(sys.modules[mod],a,_stubval(a))
 for mod,attrs in (("pandas",("DataFrame","Series","DateOffset","Timestamp","Timedelta","DatetimeIndex")),("numpy",("bool_","ndarray","float64","int64"))):
  if mod in sys.modules:
   for a in attrs:
    if not hasattr(sys.modules[mod],a): setattr(sys.modules[mod],a,type(a,(),{"__init__":lambda s,*x,**k:None}))
 if str(ROOT/"scripts") not in sys.path: sys.path.insert(0,str(ROOT/"scripts"))
 spec=importlib.util.spec_from_file_location(name+"_h25",ROOT/"scripts"/(name+".py"))
 mod=importlib.util.module_from_spec(spec)
 sys.modules[spec.name]=mod
 try: spec.loader.exec_module(mod)
 finally:
  for k in [k for k in list(sys.modules) if k.split(".")[0] in STUB]: del sys.modules[k]
 return mod
def runfn(fn,argv):
 out,err=io.StringIO(),io.StringIO()
 try:
  with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): rc=fn(argv)
 except SystemExit as e: rc=e.code
 except Exception as e: rc=f"crash:{type(e).__name__}"
 return rc,out.getvalue()+err.getvalue()
class WrapperCliHostile(unittest.TestCase):
 def test_each(self):
  for name in CLIS:
   mod=load(name)
   calls=[]
   if name in WRAPPERS:
    # Delegate is a stub root: fake records dispatch so
    # hostile argv must never reach it (char-split/crash).
    mod._delegate=lambda a,c=calls:(c.append(list(a)),0 if list(a) in (["-h"],["--help"]) else 2)[1]
   fn=getattr(mod,"main",None) or mod._main
   rc,text=runfn(fn,["--help"]); self.assertEqual(rc,0,(name,rc,text[:200]))
   for argv in (["--help","junkzzsecretzz"],["--boguszzsecretzz"],["-xzzsecretzz"],[123],["--help","--help"],"--helpzzsecretzz",123,["zzsecretzz"],["--boguszzsecretzz","--boguszzsecretzz"],["--years=zzsecretzz"],["--max-bars=zzsecretzz"],["--out=zzsecretzz","--out=zzsecretzz"]):
    rc,text=runfn(fn,argv)
    self.assertEqual(rc,2,(name,argv,rc,text[:200]))
    self.assertNotIn("zzsecretzz",text,(name,argv,text[:200]))
   if name in WRAPPERS:
    # Snapshot/help-sole refusals never dispatch; the
    # rest reach the delegate exactly, verdict is its.
    self.assertEqual(calls,[["--help"],["--boguszzsecretzz"],["-xzzsecretzz"],["zzsecretzz"],["--boguszzsecretzz","--boguszzsecretzz"],["--years=zzsecretzz"],["--max-bars=zzsecretzz"],["--out=zzsecretzz","--out=zzsecretzz"]],(name,calls))
if __name__=="__main__": unittest.main()
