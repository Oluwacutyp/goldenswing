import importlib.util,unittest,io,contextlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("wrap_h27",ROOT/"tests"/"test_wrapper_cli_hostile.py")
wrap=importlib.util.module_from_spec(spec); spec.loader.exec_module(wrap)
# Generated terminal delivery-watch chain (hostile27): bare
# argparse echoed unknown/positional/--help= secret tokens and
# crashed on non-string argv elements. Sibling terminal law:
# exact snapshot, duplicate refusal, generic _Parser error,
# help sole or mode+help only.
CLIS=['terminal_health_alert_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery', 'terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch']
def runfn(fn,argv):
 out,err=io.StringIO(),io.StringIO()
 try:
  with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): rc=fn(argv)
 except SystemExit as e: rc=e.code
 except Exception as e: rc=f"crash:{type(e).__name__}"
 return rc,out.getvalue()+err.getvalue()
class DeliveryChainCliHostile(unittest.TestCase):
 def test_each(self):
  for name in CLIS:
   mod=wrap.load(name); fn=mod.main
   mode="audit" if name.endswith("_delivery") else "watch"
   for argv in (["--help"],["-h"],[mode,"--help"],["verify","--help"]):
    rc,text=runfn(fn,argv); self.assertEqual(rc,0,(name,argv,rc,text[:200]))
   for argv in (["--help","junkzzsecretzz"],["--boguszzsecretzz"],["-xzzsecretzz"],[123],["--help","--help"],"--helpzzsecretzz",123,["--boguszzsecretzz","--boguszzsecretzz"],["--out=zzsecretzz","--out=zzsecretzz"],{"--help":1},{"zzsecretzz":1},(t for t in ["--help"]),b"--help",[None],[b"--help"],[True],[["--help"]],["--","zzsecretzz"],["--help=zzsecretzz"],["--bogus","zzsecretzz"],["zzsecretzz"],["--out","zzsecretzz","--out","zzsecretzz"],[mode,"--help","junkzzsecretzz"],[mode,"--boguszzsecretzz"]):
    rc,text=runfn(fn,argv)
    self.assertEqual(rc,2,(name,argv,rc,text[:200]))
    self.assertNotIn("zzsecretzz",text,(name,argv,text[:200]))
if __name__=="__main__": unittest.main()
