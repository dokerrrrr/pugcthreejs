import json,tempfile,unittest
from pathlib import Path
import numpy as np
from PIL import Image
from pugc_toolkit.visual_match_evidence import evidence
from pugc_toolkit.visual_match_metric import original_plane
from pugc_toolkit.visual_source_trust import assess

def paint(mode='sdk2013_modulation_rg'):
    return {'appearance':'original_local_vmt_painted_diffuse','source_shader':'worldvertextransition',
        'source_blend_mode':mode,'additional_blend_layer_not_reconstructed':False,
        'source_weight':'BSP CDispVert.m_flAlpha','source_vtf_sha256':'a'*64,
        'source_second_diffuse':{'sha256':'b'*64},'source_blend_modulation':{'sha256':'c'*64}}

class SourceTrust(unittest.TestCase):
    def test_both_material_paths_consistently_distinguish_blends(self):
        cases=[(paint(),True),(paint('vertex_linear'),True),
               (paint('vertex_only_nonstandard_shader_approximation'),False),
               (paint('vertex_only_missing_modulation_approximation'),False),
               ({'appearance':'original_local_vmt_painted_diffuse'},False),
               ({**paint(),'additional_blend_layer_not_reconstructed':True},False),
               ({**paint(),'source_blend_modulation':None},False),({**paint(),'source_second_diffuse':None},False),
               ({'appearance':'original_local_vmt_base_diffuse'},True),({'appearance':'stock_diffuse_proxy'},False)]
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'images').mkdir()
            # Measure a physical wall in a synthetic camera with sufficient registered variation.
            uv=np.indices((160,160));pic=np.stack([(uv[0]//8%2)*160+40,(uv[1]//9%2)*170+40,uv[0]%90+40],axis=-1).astype('uint8')
            Image.fromarray(pic).save(p/'images/render.png');Image.new('RGB',(160,160),(3,0,0)).save(p/'images/ids.png')
            f={'feature_id':'wall','appearance_ids':['m']}
            view={'file':'render.png','id_file':'ids.png','eye_cm':[0,-300,0],'target_cm':[0,0,0],'hfov_deg':70}
            b={'size':[160,160],'render_instance_order':['wall'],'source_views':[view],'original_photos':[]}
            # U,V,N axes of the real plane; N points toward the camera.
            axes=np.array([[1,0,0],[0,0,-1],[0,1,0]],float)
            for mat,ok in cases:
                with self.subTest(material=mat):
                    (p/'appearance-provenance.json').write_text(json.dumps({'materials':{'m':mat}}))
                    _,report,hint=evidence(b,p,[f],1,None,None)
                    self.assertEqual(report['colour_evidence_available'],ok);self.assertEqual(hint is not None,ok)
                    metric,report=original_plane(b,p,1,[f],[0,5,0],axes,[240,240,10])
                    self.assertEqual(report['material_evidence'][0]['eligible'],ok)
                    self.assertEqual(metric is not None,ok)
    def test_mixed_selection_not_silently_promoted(self):
        m={'a':paint(),'b':paint('vertex_only_nonstandard_shader_approximation')}
        f=[{'appearance_ids':['a','b']}]
        self.assertFalse(assess(m,f)[0]);self.assertFalse(assess(m,f,physical=True)[0])
