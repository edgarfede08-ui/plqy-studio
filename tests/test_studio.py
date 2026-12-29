import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import app

class StudioTests(unittest.TestCase):
    def test_recent_is_lightweight_and_sorted(self):
        records=[{"id":"1700000000000","result":{"result_percent":12},"payload":{"sample_bundle":{"name":"A"}}},
                 {"id":"1800000000000","result":{"result_percent":20},"payload":{"sample_bundle":{"name":"B"}}}]
        api=app.API()
        with patch.object(api,"projects",return_value=[]), patch.object(api,"analyses",return_value=records), patch.object(api,"get_last_session",return_value=None):
            rows=api.recent_analyses()
        self.assertEqual([r["title"] for r in rows],["B","A"])
        self.assertNotIn("payload",rows[0])

    def test_selection_order_and_processed_fallback(self):
        p={"sample_bundle":{"links":[{"label":x,"uv":[[1,2]],"pl":[[1,2]]} for x in "ABC"]}}
        r={"sample_points":[{"label":"C"},{"label":"A"}],"reference_points":[{"label":"R"}]}
        prepared=app.prepare_notebook_payload(p,r)
        self.assertEqual([l["label"] for l in prepared["sample_bundle"]["links"]],["C","A"])
        self.assertEqual(prepared["reference_bundle"]["links"],[])
        self.assertEqual(len(p["sample_bundle"]["links"]),3)

    def test_notebook_processed_and_fixed_reference(self):
        points=[{"label":"a","absorbance":0.1,"area":2},{"label":"b","absorbance":0.2,"area":4}]
        fit={"slope":20,"intercept":0,"y0":0,"r2":1}
        result={"reference_points":points,"sample_points":points,"reference_fit":fit,"sample_fit":fit,"result_percent":50}
        payload={"lambda_ex":400,"lambda0":450,"lambdaf":700,"phi_reference":50,"n_sample":1,"n_reference":1,"origin":True,"reference_fit_override":fit}
        nb=app.PLQYNotebookAgent.create(payload,result,"Prueba")
        for text in ['"Formatos"','"Funciones"','"Variables PLQY"','"Cálculo PLQY"','"Gráfica PLQY"','"PuntosRef"']:
            self.assertIn(text,nb)
        self.assertIn('"ajusteReferencia"',nb)
        self.assertNotIn('Indeterminate',nb)

    def test_home_study_management_preserves_measurements(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            study=root/"studies.json"
            project=root/"projects.json"
            study.write_text(json.dumps([{"id":"1","name":"Serie","notes":"Notas","measurements":[{"source_project_id":"2"}]}]))
            project.write_text(json.dumps([{"id":"2","project_name":"Medición"}]))
            with patch.object(app,"MEASUREMENT_PROJECT_FILE",study), patch.object(app,"PROJECT_FILE",project):
                api=app.API()
                self.assertTrue(api.manage_home_item("study","1","pin",{"pinned":True})["ok"])
                self.assertTrue(json.loads(study.read_text())[0]["pinned"])
                self.assertTrue(api.manage_home_item("study","1","edit",{"title":"Nueva","notes":"Detalle"})["ok"])
                self.assertEqual(json.loads(study.read_text())[0]["name"],"Nueva")
                self.assertTrue(api.manage_home_item("study","1","delete")["ok"])
                self.assertEqual(len(json.loads(project.read_text())),1)

    def test_home_analysis_pin_and_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"analyses.json"
            path.write_text(json.dumps([{"id":"1","project_name":"Original"}]))
            with patch.object(app,"DATA_DIR",root):
                api=app.API()
                self.assertTrue(api.manage_home_item("analysis","1","edit",{"title":"Visible"})["ok"])
                self.assertTrue(api.manage_home_item("analysis","1","pin",{"pinned":True})["ok"])
            record=json.loads(path.read_text())[0]
            self.assertEqual(record["display_name"],"Visible")
            self.assertEqual(record["project_name"],"Original")
            self.assertTrue(record["pinned"])

    def test_numeric_fit(self):
        points=[{"absorbance":x,"area":3*x+2} for x in (1,2,3)]
        fit=app._fit(points,False)
        self.assertAlmostEqual(fit["slope"],3)
        self.assertAlmostEqual(fit["intercept"],2)
        self.assertAlmostEqual(fit["r2"],1)

if __name__=="__main__": unittest.main()
