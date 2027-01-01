import importlib.util,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("seam",ROOT/"tests/test_seam_cli_hostile.py")
seam=importlib.util.module_from_spec(spec); spec.loader.exec_module(seam)
CLIS=["geometry_variants","hierarchy_variants","invfloor_variants","management_variants","paul_setups_variants","playbook_quality_variants","range_promotion_report","research_harness_proof","test_fvg_htf","test_tier1_veto"]
class VariantsCliHostile(unittest.TestCase):
 def test_each(self):
  for name in CLIS:
   mod=seam.load(name)
   rc,text=seam.run(name,mod,["--help"]); self.assertEqual(rc,0,(name,rc,text[:200]))
   for argv in (["--help","junkzzsecretzz"],["--boguszzsecretzz"],[123],["--help","--help"],"--helpzzsecretzz",123,["zzsecretzz"],["--zzsecretzz","a","--zzsecretzz","b"]):
    rc,text=seam.run(name,mod,argv)
    # range/research positional zzsecretzz is a path: generic refusal rc1/2, never echo
    self.assertIn(rc,(1,2),(name,argv,rc,text[:200]))
    self.assertNotIn("zzsecretzz",text,(name,argv,text[:200]))
if __name__=="__main__": unittest.main()
