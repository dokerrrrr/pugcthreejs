"""Ground selection across long-standing and new author entry points. No client claims."""
from pathlib import Path
import io, json, subprocess, sys, tempfile, unittest
from pugc_toolkit.ground_mode import area_surface, get, copy_mode
from pugc_toolkit.cli_protocol import CliError
from pugc_toolkit.ugc_project import decode_raw

class GroundPolicy(unittest.TestCase):
    def test_selection_matrix_and_explicit_overrides(self):
        for mode,test in ((None,"top"),("native-island","terrain"),("independent-ground","placements"),("above-island","placements")):
            self.assertEqual(area_surface(mode,None,False,[]),test)
        with self.assertRaises(CliError):
            area_surface("undecided",None,False,[])
        for mode in (None,"undecided","native-island","independent-ground","above-island"):
            for explicit in ("terrain","placements","top"):
                self.assertEqual(area_surface(mode,explicit,False,[]),explicit)
            self.assertEqual(area_surface(mode,None,True,[]),"placements")
        self.assertEqual(area_surface("undecided",None,False,["specific-floor"]),"placements")

    def test_python_map_constructor_used_by_custom_builders(self):
        from pugc_toolkit.ugc_project import new_game_project
        self.assertEqual(new_game_project("SDK")["ground_mode"],"undecided")
        for mode in ("native-island","independent-ground","above-island"):
            p=new_game_project("SDK",ground_mode=mode)
            self.assertEqual(p["ground_mode"],mode);self.assertNotIn("ground_mode",p["game"])
        self.assertNotIn("ground_mode",new_game_project("Manual",ground_mode=None))
        with self.assertRaises(ValueError):new_game_project("SDK",ground_mode="island")

    def test_unmarked_is_not_guessed_and_invalid_is_rejected(self):
        dest={}
        copy_mode({"schema":2},dest); self.assertEqual(dest,{})
        for value in (None,False,[],{},"island",""):
            with self.assertRaises(ValueError): get({"schema":2,"ground_mode":value})
        with self.assertRaises(ValueError): get({"schema":1,"ground_mode":"native-island"})

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.d=Path(self.tmp.name)

    def call(self,*a,code=0):
        p=subprocess.run([sys.executable,"-m","pugc_toolkit","--agent",*map(str,a)],capture_output=True)
        r=json.loads(p.stdout)
        if code==0:self.assertEqual((p.returncode,r["exit_code"]),(0,0),r)
        else:self.assertNotEqual(p.returncode,0,r)
        return r

    def test_init_change_rebuild_import_unchanged_game_payload(self):
        p=self.d/"base.json"; target=self.d/"map.pugc"; imported=self.d/"current.json"
        d=self.call("init",p,"--name","Solo")["data"]
        self.assertEqual(d["ground_mode"],"undecided")
        self.call("build",p,target);before=target.read_bytes()
        mode=self.call("ground-mode",p,"--set","independent-ground","--expect-project-sha256",d["project_sha256"])["data"]
        self.assertNotEqual(mode["project_sha256"],d["project_sha256"])
        self.call("ground-mode",p,"--set","native-island","--expect-project-sha256",d["project_sha256"],code=1)
        self.assertEqual(self.call("inspect",p)["data"]["ground_mode"],"independent-ground")
        self.call("build",p,target);self.assertEqual(before,target.read_bytes())
        raw=decode_raw(target.read_bytes()); self.assertNotIn("ground_mode",raw)
        self.assertEqual(json.loads(target.with_suffix(".pugc.json").read_text())["ground_mode"],"independent-ground")
        self.call("import",target,imported);self.assertEqual(self.call("ground-mode",imported)["data"]["ground_mode"],"independent-ground")
        self.call("import",target,self.d/"bare.json","--ignore-receipt")
        self.assertEqual(self.call("ground-mode",self.d/"bare.json")["data"]["ground_mode"],"unmarked")

    def test_undecided_never_loads_an_island_for_implicit_floor(self):
        p=self.d/"new.json"; self.call("init",p,"--name","Ground")
        result=self.call("area",10,20,30,40,"--map",p,"--base-level",self.d/"not-available.glb","--offline",code=1)
        self.assertEqual(result["diagnostics"][0]["code"],"ground_mode_undecided")

    def test_sites_is_not_a_custom_ground_solver(self):
        for mode in ("undecided","independent-ground","above-island"):
            p=self.d/(mode+".json");self.call("init",p,"--name","Site","--ground-mode",mode)
            result=self.call("area",10,20,30,40,"--sites",self.d/"absent.json","--map",p,"--offline",code=1)
            self.assertEqual(result["diagnostics"][0]["code"],"site_search_is_island_only")

    def test_legacy_and_guarded_reference_still_use_existing_paths(self):
        for flag in ("--legacy-layout","--manual-reference"):
            p=self.d/(flag+".json")
            self.call("init",p,"--name","Preserve",flag)
            self.assertNotIn("ground_mode",json.loads(p.read_text()))
            self.call("init",self.d/"bad.json","--name","No",flag,"--ground-mode","above-island",code=1)
        p=self.d/"--manual-reference.json"
        self.assertEqual(json.loads(p.read_text())["placement_policy"],"explicit-reference/1")

    def test_invalid_mode_and_stale_mode_do_not_modify_project(self):
        p=self.d/"bad.json"
        self.call("init",p,"--name","Bad","--ground-mode","sea",code=1);self.assertFalse(p.exists())
        self.call("init",p,"--name","Guard","--ground-mode","above-island");before=p.read_bytes()
        self.call("ground-mode",p,"--set","native-island",code=1)
        self.assertEqual(before,p.read_bytes())
        self.call("ground-mode",p,"--set","native-island","--expect-project-sha256","stale",code=1)
        self.assertEqual(before,p.read_bytes())

    def test_floor_source_rejects_stale_tampered_companion(self):
        p=self.d/"p.json"; m=self.d/"s.pugc"
        self.call("init",p,"--name","P","--ground-mode","independent-ground");self.call("build",p,m)
        j=m.with_suffix(".pugc.json");r=json.loads(j.read_text());r["pugc_sha256"]="0"*64;j.write_text(json.dumps(r))
        e=self.call("area",10,10,50,50,"--map",m,"--offline",code=1)
        self.assertIn("SHA-256",e["diagnostics"][0]["message"])

if __name__=="__main__":unittest.main()
