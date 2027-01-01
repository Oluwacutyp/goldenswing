import importlib.util,unittest,io,contextlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("wrap_h29",ROOT/"tests"/"test_wrapper_cli_hostile.py")
wrap=importlib.util.module_from_spec(spec); spec.loader.exec_module(wrap)
CLIS=["acceptance","anchor_autopsy","composition_replay","family_binding_probe","fib_ext_replay","fit_bundle_readiness","floor_repair_replay","funnel_seam_expectancy","funnel_seam_replay","fx_pairs_replay","gate_evaluation","remeasure_fresh_level","risk_calibration","sweep_reclaim_replay","test_fvg_limit_parity","validate_candle_confirm","validate_new_playbooks"]
def runfn(fn,argv):
 out,err=io.StringIO(),io.StringIO()
 try:
  with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): rc=fn(argv)
 except SystemExit as e: rc=e.code
 except Exception as e: rc=f"crash:{type(e).__name__}"
 return rc,out.getvalue()+err.getvalue()
class GuardtailCliHostile(unittest.TestCase):
 def test_each(self):
  for name in CLIS:
   mod=wrap.load(name); fn=mod.main
   rc,text=runfn(fn,["--help"]); self.assertEqual(rc,0,(name,rc,text[:200]))
   for argv in (["--help","junkzzsecretzz"],["--boguszzsecretzz"],["-xzzsecretzz"],[123],["--help","--help"],"--helpzzsecretzz",123,{"--help":1},{"zzsecretzz":1},(t for t in ["--help"]),(t for t in ["zzsecretzz"]),{"--help"},b"--help"):
    rc,text=runfn(fn,argv)
    self.assertEqual(rc,2,(name,argv,rc,text[:200]))
    self.assertNotIn("zzsecretzz",text,(name,argv,text[:200]))
if __name__=="__main__": unittest.main()
