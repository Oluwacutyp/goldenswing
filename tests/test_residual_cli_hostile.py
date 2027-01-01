import importlib.util,sys,unittest,io,contextlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("seam",ROOT/"tests/test_seam_cli_hostile.py")
seam=importlib.util.module_from_spec(spec); spec.loader.exec_module(seam)
CLIS=["autostart_watchdog","backtest_full_engine","chart_artifact","compact_journal","measure_context_maps","vertical_slice","sensitivity_marco_touches","terminal_continuity","terminal_evidence","terminal_health","terminal_health_alert","terminal_index_anchor","terminal_rebind_proof","terminal_retention_audit","terminal_snapshot","terminal_snapshot_archive","terminal_snapshot_retention","terminal_snapshot_runbook"]
def runfn(fn,argv):
 out,err=io.StringIO(),io.StringIO()
 try:
  with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): rc=fn(argv)
 except SystemExit as e: rc=e.code
 except Exception as e: rc=f"crash:{type(e).__name__}"
 return rc,out.getvalue()+err.getvalue()
class ResidualCliHostile(unittest.TestCase):
 def test_each(self):
  for name in CLIS:
   mod=seam.load(name)
   for k in [k for k in sys.modules if k.split(".")[0] in ("goldenswing","numpy","pandas","sklearn","scipy")]:
    del sys.modules[k]
   rc,text=runfn(mod.main,["--help"]); self.assertEqual(rc,0,(name,rc,text[:200]))
   argvs=[["--help","junkzzsecretzz"],["--boguszzsecretzz"],["-xzzsecretzz"],[123],["--help","--help"],"--helpzzsecretzz",123,["--boguszzsecretzz","--boguszzsecretzz"]]
   if name!="compact_journal": argvs.append(["zzsecretzz"])
   else: argvs += [["a","b","--boguszzsecretzz"],["a","b","extrazzsecretzz"],["--keep-days=zzsecretzz","a","b"]]
   for argv in argvs:
    rc,text=runfn(mod.main,argv)
    self.assertEqual(rc,2,(name,argv,rc,text[:200]))
    self.assertNotIn("zzsecretzz",text,(name,argv,text[:200]))
if __name__=="__main__": unittest.main()
