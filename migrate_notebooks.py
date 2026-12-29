#!/usr/bin/env python3
"""Genera cuadernos laterales sin alterar los registros ni los espectros originales."""
import argparse
import copy
import hashlib
import json
import re
from pathlib import Path
from app import (APP_DIR, DATA_DIR, PLQYNotebookAgent, _recover_notebook_sources,
                 prepare_notebook_payload, _notebook_digest, _notebook_text_cell, _notebook_code_cell,
                 _notebook_subsection, _wl_quote, _wl_points, _wl_num)

VERSION = 2

def calibration_notebook(record, name):
    """Cuaderno de referencia o comparación a partir de sus puntos registrados."""
    cells=[_notebook_text_cell(name,"Title"),
           _notebook_text_cell(record.get("notes") or "Datos conservados del registro original."),
           _notebook_subsection("Formatos",[
               _notebook_code_cell('plqyFormat = {Frame -> True, FrameStyle -> Directive[Black, Thick, 12], FrameLabel -> {"Abs. de excitación", "Intensidad PL"}, LabelStyle -> Directive[Bold], PlotRange -> All};',1)
           ],"Subtitle")]
    groups=[]
    if "points" in record:
        groups=[(record.get("name") or name,record["points"],record.get("fit") or {})]
    else:
        groups=[(record.get("reference_name") or "Referencia",record.get("reference_points") or [],record.get("reference_fit") or {})]
        for analysis in record.get("analyses") or []:
            result=analysis.get("result") or {}
            groups.append((analysis.get("sample_label") or "Analito",result.get("sample_points") or [],result.get("sample_fit") or {}))
    counter=2
    symbols=[]
    lines=[]
    for i,(label,points,fit) in enumerate(groups,1):
        if not points: continue
        symbol="puntosSerie"+str(i)
        symbols.append(symbol)
        code=symbol+" = "+_wl_points(points)+";"
        group=[_notebook_code_cell(code,counter)]; counter+=1
        if "slope" in fit:
            lines.append(_wl_num(fit["slope"])+"*x + "+_wl_num(fit.get("intercept",0)))
            group.append(_notebook_code_cell("ajusteSerie"+str(i)+" = {m -> "+_wl_num(fit["slope"])+", b -> "+_wl_num(fit.get("intercept",0))+"};",counter)); counter+=1
        cells.append(_notebook_subsection(label,group,"Subtitle"))
    if symbols:
        data="{"+", ".join(symbols)+"}"
        graph=("series = "+data+"; xMin = Min[Join @@ (#[[All, 1]] & /@ series)]; xMax = Max[Join @@ (#[[All, 1]] & /@ series)]; ")
        graph+="Show[{ListPlot["+data+", Evaluate[Sequence @@ plqyFormat], PlotLegends -> Automatic]"
        if lines:
            graph+=", Plot[{" + ", ".join(lines) + "}, {x, xMin, xMax}]"
        graph+="}, PlotRange -> All]"
        cells.append(_notebook_subsection("Gráfica PLQY",[
            _notebook_code_cell(graph,counter)
        ],"Subtitle"))
    return "(* Content-type: application/vnd.wolfram.mathematica *)\n\nNotebook[{\n"+",\n".join(cells)+"\n},WindowTitle->"+_wl_quote(name)+',StyleDefinitions->"Default.nb"]'

def migrate(output, force=False):
    output=Path(output)
    output.mkdir(parents=True,exist_ok=True)
    manifest_path=output/"indice.json"
    try: previous=json.loads(manifest_path.read_text(encoding="utf-8")).get("records",{})
    except (FileNotFoundError,json.JSONDecodeError): previous={}
    records={}
    errors=[]
    for kind,filename in (("analysis","analyses.json"),("project","projects.json")):
        for record in json.loads((DATA_DIR/filename).read_text(encoding="utf-8")):
            rid=str(record.get("id") or "")
            key=kind+"-"+rid
            payload=record.get("payload") or {}
            result=record.get("result") or {}
            if not rid or not result.get("reference_points") or not result.get("sample_points"):
                errors.append({"record":key,"error":"Faltan puntos de referencia o analito."})
                continue
            digest=_notebook_digest(record)
            title=(payload.get("sample_bundle") or {}).get("name") or record.get("sample_label") or "Analito"
            safe=re.sub(r"[^\w.-]+","_",str(title),flags=re.UNICODE).strip("._")[:70] or "Analito"
            name=f"{safe}_{key}.nb"
            dest=output/name
            old=previous.get(key,{})
            if not force and old.get("digest")==digest and dest.is_file():
                records[key]=old
                continue
            try:
                p=copy.deepcopy(payload)
                p["datasets"]=copy.deepcopy(record.get("datasets") or {})
                p.setdefault("reference_name",record.get("reference_name") or "")
                p.setdefault("sample_name",title)
                p=_recover_notebook_sources(p)
                prepared=prepare_notebook_payload(p,result)
                modes={role:("espectros" if (prepared.get(role+"_bundle") or {}).get("links") else "puntos procesados") for role in ("reference","sample")}
                notebook=PLQYNotebookAgent.create(prepared,result,safe)
                temp=dest.with_suffix(".nb.tmp")
                temp.write_text(notebook,encoding="utf-8")
                temp.replace(dest)
                records[key]={"file":name,"digest":digest,"data":modes,"result_percent":result.get("result_percent")}
                print(key,name,modes,flush=True)
            except Exception as exc:
                errors.append({"record":key,"error":str(exc)})
    for kind,filename in (("reference","references.json"),("comparison","comparisons.json")):
        for record in json.loads((DATA_DIR/filename).read_text(encoding="utf-8")):
            rid=str(record.get("id") or "")
            key=kind+"-"+rid
            title=record.get("name") or record.get("project_name") or kind
            safe=re.sub(r"[^\w.-]+","_",str(title),flags=re.UNICODE).strip("._")[:70] or kind
            name=f"{safe}_{key}.nb"
            dest=output/name
            digest=hashlib.sha256(json.dumps([VERSION,"calibration-2",record],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            old=previous.get(key,{})
            if not force and old.get("digest")==digest and dest.is_file():
                records[key]=old
                continue
            try:
                temp=dest.with_suffix(".nb.tmp")
                temp.write_text(calibration_notebook(record,safe),encoding="utf-8")
                temp.replace(dest)
                records[key]={"file":name,"digest":digest,"data":"puntos procesados"}
            except Exception as exc: errors.append({"record":key,"error":str(exc)})
    manifest={"format_version":VERSION,"records":records,"errors":errors}
    tmp=manifest_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(manifest_path)
    return manifest

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,default=APP_DIR/"Notebooks_Wolfram")
    parser.add_argument("--force",action="store_true")
    args=parser.parse_args()
    report=migrate(args.output,args.force)
    print(f"Cuadernos: {len(report['records'])}. Errores: {len(report['errors'])}")
    raise SystemExit(bool(report["errors"]))
