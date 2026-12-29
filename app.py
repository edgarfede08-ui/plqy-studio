#!/usr/bin/env python3
"""PLQY Studio: administración de carpetas y análisis de PLQY relativo."""
from __future__ import annotations
import base64, csv, io, json, math, re, subprocess, time, uuid
import copy, hashlib
from datetime import datetime
from functools import lru_cache
from pathlib import Path
import numpy as np
import webview

APP_DIR=Path(__file__).resolve().parent
DATA_DIR=APP_DIR/"data"
DATA_DIR.mkdir(exist_ok=True)
EQUIPMENT_FILE=DATA_DIR/"equipments.json"
REFERENCE_FILE=DATA_DIR/"references.json"
PROJECT_FILE=DATA_DIR/"projects.json"
MEASUREMENT_PROJECT_FILE=DATA_DIR/"measurement_projects.json"
SESSION_FILE=DATA_DIR/"last_session.json"
NUMBER=re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?$")
EXTENSIONS={".csv",".ssm",".smm",".txt",".tsv",".xlsx",".xlsm"}
DEFAULT_EQUIPMENTS=[
 {"name":"UV-Vis · exportación CSV por pares","extensions":".csv, .txt, .tsv","delimiter":"auto","header_rows":2,"layout":"paired","x_label":"Longitud de onda","y_label":"Absorbancia","x_unit":"nm","y_unit":"u.a."},
 {"name":"Cary 5000 · pares X/Y por medición","extensions":".csv, .txt, .tsv","delimiter":"auto","header_rows":2,"layout":"paired","x_label":"Longitud de onda","y_label":"Absorbancia","x_unit":"nm","y_unit":"u.a."},
 {"name":"UV-Vis · X común y varias absorbancias","extensions":".csv, .txt, .tsv","delimiter":"auto","header_rows":2,"layout":"shared_x","x_label":"Longitud de onda","y_label":"Absorbancia","x_unit":"nm","y_unit":"u.a."},
 {"name":"STELLAR NET · espectro SSM","extensions":".ssm, .smm, .txt","delimiter":"espacios","header_rows":2,"layout":"single","x_label":"Longitud de onda","y_label":"Intensidad","x_unit":"nm","y_unit":"cuentas"},
 {"name":"Genérico · CSV/TSV/XLSX","extensions":".csv, .tsv, .txt, .xlsx","delimiter":"auto","header_rows":1,"layout":"paired","x_label":"X","y_label":"Y","x_unit":"","y_unit":""}
]

def _number(value):
    value=str(value).strip().replace("−","-")
    if not NUMBER.fullmatch(value): raise ValueError("Dato no numérico")
    n=float(value)
    if not math.isfinite(n): raise ValueError("Dato no finito")
    return n

def _numeric(value):
    try: _number(value); return True
    except (ValueError,TypeError): return False

def read_table(path_text, equipment=None):
    path=Path(path_text)
    if path.suffix.lower() in (".xlsx",".xlsm"):
        import openpyxl
        workbook=openpyxl.load_workbook(path,read_only=True,data_only=True)
        sheet=workbook.active
        rows=[list(row) for row in sheet.iter_rows(values_only=True)]
        workbook.close()
    else:
        raw=path.read_bytes()
        text=raw.decode("utf-16" if raw.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig")
        lines=text.splitlines()
        rows=[]
        if path.suffix.lower() in (".ssm",".smm"):
            for line in lines:
                fields=line.split()
                if len(fields)>=2:
                    try: rows.append([_number(fields[0]),_number(fields[1])])
                    except ValueError: pass
            if len(rows)<3: raise ValueError("No hallé filas de longitud de onda e intensidad en el SSM.")
            rows=[["Longitud de onda (nm)","Intensidad"]]+rows
        else:
            first=next((line for line in lines if line.strip()),"")
            delimiter="\t" if "\t" in first else ";" if first.count(";")>first.count(",") else ","
            rows=list(csv.reader(io.StringIO(text),delimiter=delimiter)) if delimiter in first else [line.split() for line in lines]
    rows=[list(row) for row in rows if any(v is not None and str(v).strip() for v in row)]
    if len(rows)<3: raise ValueError("El archivo necesita datos numéricos además de sus encabezados.")
    width=max(map(len,rows)); rows=[r+[""]*(width-len(r)) for r in rows]
    header_count=int((equipment or {}).get("header_rows",2))
    start=next((i for i,row in enumerate(rows) if sum(_numeric(v) for v in row)>=2),None)
    if start is None: raise ValueError("No detecté columnas numéricas en el archivo.")
    header_rows=rows[:start][-max(header_count,1):]
    headers=[]
    for col in range(width):
        pieces=[]
        for hrow in header_rows:
            label=str(hrow[col]).strip()
            if label and label.lower() not in ("wavelength (nm)","wavelength","abs","intensity","counts") and label not in pieces:
                pieces.append(label)
        final=str(header_rows[-1][col]).strip() if header_rows else ""
        if final and final.lower() in ("abs","intensity","counts","wavelength (nm)","wavelength"): pieces.append(final)
        headers.append(" / ".join(pieces) or f"Columna {col+1}")
    data=[[] for _ in range(width)]
    for row in rows[start:]:
        for col in range(width):
            try: data[col].append(_number(row[col]))
            except (IndexError,ValueError): data[col].append(None)
    usable=[i for i,col in enumerate(data) if sum(v is not None for v in col)>=3]
    if len(usable)<2: raise ValueError("No hay al menos dos columnas con datos numéricos suficientes.")
    return {"path":str(path.resolve()),"name":path.name,"extension":path.suffix.lower(),"columns":headers,"data":data,"usable":usable,"layout":(equipment or {}).get("layout","paired"),"row_count":len(data[0]) if data else 0}

def _curve(points):
    values=sorted((float(x),float(y)) for x,y in points if x is not None and y is not None)
    if len(values)<3: raise ValueError("Cada espectro requiere por lo menos tres puntos válidos.")
    if len({x for x,_ in values})!=len(values): raise ValueError("Hay longitudes de onda repetidas en un espectro.")
    return values

def _interp(points,x):
    points=_curve(points)
    if x<points[0][0] or x>points[-1][0]: raise ValueError(f"{x:g} nm está fuera del espectro; no se extrapola.")
    return float(np.interp(x,[p[0] for p in points],[p[1] for p in points]))

def _integrate(points,lo,hi,blank=None):
    points=_curve(points)
    if not lo<hi: raise ValueError("λ₀ debe ser menor que λf.")
    if lo<points[0][0] or hi>points[-1][0]: raise ValueError("La ventana de integración rebasa el espectro PL.")
    grid=[lo]+[x for x,_ in points if lo<x<hi]+[hi]
    intensity=np.interp(grid,[p[0] for p in points],[p[1] for p in points])
    if blank:
        blank=_curve(blank)
        if lo<blank[0][0] or hi>blank[-1][0]: raise ValueError("El blanco PL no cubre toda la ventana de integración.")
        intensity-=np.interp(grid,[p[0] for p in blank],[p[1] for p in blank])
    return float(np.trapezoid(intensity,grid))

def _fit(points,origin):
    x=np.array([p["absorbance"] for p in points],float); y=np.array([p["area"] for p in points],float)
    if len(x)<2 or len(np.unique(x))<2: raise ValueError("Cada serie necesita al menos dos absorbancias distintas.")
    if origin:
        den=float(x@x)
        if den==0: raise ValueError("Las absorbancias son cero; no se puede ajustar al origen.")
        m=float(x@y/den); b=0.0
    else: m,b=map(float,np.polyfit(x,y,1))
    pred=m*x+b; total=float(np.sum((y-y.mean())**2)); residual=float(np.sum((y-pred)**2))
    return {"slope":m,"intercept":b,"r2":1-residual/total if total else 1.0,"y0":b}

def _read_json(path,default):
    try: return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError: return default
    except json.JSONDecodeError as exc: raise ValueError(f"El archivo {path} contiene JSON inválido.") from exc

def _write_json(path,value):
    """Escribe JSON compacto, de forma atómica, y evita escrituras idénticas."""
    path=Path(path)
    content=json.dumps(value,ensure_ascii=False,separators=(",",":"))
    try:
        if path.read_text(encoding="utf-8")==content: return
    except (FileNotFoundError,OSError):
        pass
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+".tmp")
    temp.write_text(content,encoding="utf-8")
    temp.replace(path)

@lru_cache(maxsize=12)
def _read_table_cached(path_text,mtime_ns,size,equipment_json):
    equipment=json.loads(equipment_json) if equipment_json else None
    return read_table(path_text,equipment)

@lru_cache(maxsize=32)
def _read_curve_cached(path_text,mtime_ns,size,x_column,y_column):
    table=_read_table_cached(path_text,mtime_ns,size,"")
    x=int(x_column); y=int(y_column)
    if x<0 or y<0 or x>=len(table["data"]) or y>=len(table["data"]):
        raise ValueError(f"Las columnas {x+1} y {y+1} no existen en {Path(path_text).name}.")
    xs,ys=table["data"][x],table["data"][y]
    return tuple((float(a),float(b)) for a,b in zip(xs,ys) if a is not None and b is not None)

def _source_curve(source):
    if not source or not source.get("path"):
        return []
    path=Path(source["path"]).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"No encuentro el archivo fuente: {path}")
    stat=path.stat()
    return list(_read_curve_cached(str(path),stat.st_mtime_ns,stat.st_size,int(source.get("x_column",0)),int(source.get("y_column",1))))

class API:
    def choose_folder(self):
        choice=webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG,allow_multiple=False)
        if not choice: return None
        return str(Path(choice[0] if isinstance(choice,(list,tuple)) else choice).resolve())

    def scan_folder(self,path):
        root=Path(path).resolve()
        if not root.is_dir(): return {"error":"La ruta seleccionada no es una carpeta."}
        files=[]
        for file in sorted(root.rglob("*")):
            if file.is_file() and file.suffix.lower() in EXTENSIONS and ".plqy_studio" not in file.parts and "Resultados_PLQY" not in file.parts:
                name=file.stem.lower(); tokens=set(re.split(r"[^a-z0-9]+",name))
                is_pl=file.suffix.lower() in (".ssm",".smm") or bool(tokens & {"pl","emission","fluorescence","luminescence"})
                is_uv=bool(tokens & {"uv","uvvis","abs","absorbance"})
                technique="PL" if is_pl else "UV-Vis" if is_uv else "UV-Vis"
                blank=bool(tokens & {"blank","blanco","a0","c0"})
                if blank: technique="Blanco PL" if is_pl else "Blanco UV-Vis"
                files.append({"path":str(file.resolve()),"name":file.name,"relative_path":file.relative_to(root).as_posix(),"extension":file.suffix.lower(),"technique":technique,"equipment":"","selected_columns":None,"metadata":{}})
        return {"path":str(root),"name":root.name,"files":files}

    def choose_file(self):
        choice=webview.windows[0].create_file_dialog(webview.OPEN_DIALOG,allow_multiple=False,
                  file_types=["Archivos de datos (*.csv;*.ssm;*.smm;*.txt;*.tsv;*.xlsx)","Todos (*.*)"])
        return (choice[0] if isinstance(choice,(list,tuple)) else choice) if choice else None

    def choose_export_path(self, suggested_name, extension, preferred_folder=None):
        extensions={".csv":"CSV (*.csv)",".nb":"Notebook Mathematica (*.nb)",".png":"Imagen PNG (*.png)",".pdf":"Reporte PDF (*.pdf)"}
        ext=str(extension or "").lower()
        if ext not in extensions: return {"error":"Formato de exportación no disponible."}
        folder=Path(preferred_folder or "").expanduser() if preferred_folder else Path.home()
        if not folder.is_dir(): folder=Path.home()
        name=Path(str(suggested_name or "PLQY" )).name
        if Path(name).suffix.lower()!=ext: name+=ext
        choice=webview.windows[0].create_file_dialog(webview.SAVE_DIALOG,directory=str(folder),save_filename=name,
                    file_types=[extensions[ext],"Todos (*.*)"])
        return {"path":str(Path(choice[0] if isinstance(choice,(list,tuple)) else choice).expanduser())} if choice else None

    def save_png(self, path_text, data_url):
        try:
            if not str(data_url).startswith("data:image/png;base64,"):
                return {"error":"La imagen recibida no es un PNG válido."}
            data=base64.b64decode(str(data_url).split(",",1)[1],validate=True)
            if not data.startswith(b"\x89PNG\r\n\x1a\n"): return {"error":"El contenido no tiene firma PNG."}
            path=Path(path_text).expanduser()
            if path.suffix.lower()!=".png": path=path.with_suffix(".png")
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
            return {"path":str(path.resolve())}
        except Exception as exc: return {"error":str(exc)}

    def save_report_image(self, path_text, data_url, output_format):
        """Guarda la misma página raster como PNG o como PDF de una sola página."""
        try:
            if output_format not in ("png","pdf"): return {"error":"Formato de reporte no disponible."}
            if not str(data_url).startswith("data:image/png;base64,"):
                return {"error":"El reporte no se recibió como PNG válido."}
            encoded=str(data_url).split(",",1)[1]
            if len(encoded)>32_000_000: return {"error":"La imagen del reporte excede el tamaño permitido."}
            data=base64.b64decode(encoded,validate=True)
            if not data.startswith(b"\x89PNG\r\n\x1a\n"): return {"error":"El contenido no tiene firma PNG."}
            from PIL import Image
            with Image.open(io.BytesIO(data)) as image:
                if image.format!="PNG" or image.width*image.height>12_000_000:
                    return {"error":"La imagen del reporte no es válida o supera la resolución permitida."}
                image.load()
                image=image.convert("RGB")
                path=Path(path_text).expanduser()
                ext=".pdf" if output_format=="pdf" else ".png"
                if path.suffix.lower()!=ext: path=path.with_suffix(ext)
                path.parent.mkdir(parents=True,exist_ok=True)
                if output_format=="png":
                    temp=path.with_name(path.name+".tmp")
                    temp.write_bytes(data)
                else:
                    buffer=io.BytesIO()
                    image.save(buffer,format="PDF",resolution=300.0,save_all=False)
                    temp=path.with_name(path.name+".tmp")
                    temp.write_bytes(buffer.getvalue())
            temp.replace(path)
            return {"path":str(path.resolve()),"format":output_format,"pages":1}
        except Exception as exc: return {"error":str(exc)}

    def read_file(self,path,equipment_name=""):
        equip=next((e for e in self.get_equipments() if e["name"]==equipment_name),None)
        resolved=Path(path).expanduser().resolve(); stat=resolved.stat()
        profile=json.dumps(equip,ensure_ascii=False,sort_keys=True,separators=(",",":")) if equip else ""
        return _read_table_cached(str(resolved),stat.st_mtime_ns,stat.st_size,profile)

    def get_equipments(self):
        custom=_read_json(EQUIPMENT_FILE,[])
        default_names={e["name"] for e in DEFAULT_EQUIPMENTS}
        deleted={e.get("_deleted_builtin") for e in custom if e.get("_deleted_builtin")}
        overrides={}
        extras=[]
        for profile in custom:
            if profile.get("_deleted_builtin"): continue
            builtin=profile.get("_builtin_name") or (profile.get("name") if profile.get("name") in default_names else None)
            if builtin in default_names: overrides[builtin]=profile
            else: extras.append(profile)
        result=[]
        for default in DEFAULT_EQUIPMENTS:
            if default["name"] in deleted: continue
            profile=overrides.get(default["name"])
            result.append({**default,**(profile or {}),"_builtin_name":default["name"]})
        return result+extras

    def save_equipment(self,equipment):
        if not equipment.get("name","").strip(): return {"error":"Escribe un nombre para el equipo."}
        custom=_read_json(EQUIPMENT_FILE,[])
        if any(e.get("name")==equipment["name"] for e in self.get_equipments()): return {"error":"Ya existe un equipo con ese nombre; usa Editar para modificarlo."}
        custom=[e for e in custom if e.get("_deleted_builtin")!=equipment["name"]]
        profile=dict(equipment); profile.pop("_builtin_name",None)
        custom.append(profile); _write_json(EQUIPMENT_FILE,custom)
        return {"equipments":self.get_equipments()}

    def update_equipment(self,original_name,equipment):
        name=equipment.get("name","").strip()
        if not name: return {"error":"Escribe un nombre para el equipo."}
        current=next((e for e in self.get_equipments() if e.get("name")==original_name),None)
        if current is None: return {"error":"No encontré el equipo que intentas editar."}
        if name!=original_name and any(e.get("name")==name for e in self.get_equipments()):
            return {"error":"Ya existe otro equipo con ese nombre."}
        custom=_read_json(EQUIPMENT_FILE,[])
        builtin=current.get("_builtin_name")
        custom=[e for e in custom if e.get("name")!=original_name and not (builtin and e.get("_builtin_name")==builtin)]
        profile=dict(equipment); profile.pop("_builtin_name",None)
        if builtin: profile["_builtin_name"]=builtin
        custom.append(profile)
        _write_json(EQUIPMENT_FILE,custom)
        return {"equipments":self.get_equipments()}

    def delete_equipment(self,name):
        current=next((e for e in self.get_equipments() if e.get("name")==name),None)
        if current is None: return {"error":"No encontré el equipo que intentas eliminar."}
        custom=_read_json(EQUIPMENT_FILE,[])
        builtin=current.get("_builtin_name")
        custom=[e for e in custom if e.get("name")!=name and not (builtin and e.get("_builtin_name")==builtin) and not (builtin and e.get("_deleted_builtin")==builtin)]
        if builtin: custom.append({"_deleted_builtin":builtin})
        _write_json(EQUIPMENT_FILE,custom)
        return {"equipments":self.get_equipments()}

    def references(self): return _read_json(REFERENCE_FILE,[])

    def analyses(self): return _read_json(DATA_DIR/"analyses.json",[])

    def comparisons(self): return _read_json(DATA_DIR/"comparisons.json",[])

    def projects(self): return _read_json(PROJECT_FILE,[])

    def recent_analyses(self):
        """Devuelve únicamente metadatos para la pantalla inicial."""
        rows=[]
        projects=self.projects(); analyses=self.analyses()
        session=self.get_last_session()
        known={str(r.get("id")) for r in projects+analyses if r.get("id")}
        sessions=[session] if isinstance(session,dict) and str(session.get("id") or "") not in known else []
        for kind,records in (("project",projects),("analysis",analyses),("session",sessions)):
            for record in records:
                result=record.get("result") or {}
                if not result or not record.get("payload"): continue
                rid=str(record.get("id") or "")
                if not rid: continue
                try: stamp=int(rid)/1000 if rid.isdigit() and len(rid)==13 else 0
                except ValueError: stamp=0
                for key in ("updated_at","created_at","saved_at"):
                    value=record.get(key)
                    if not isinstance(value,str): continue
                    try:
                        parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
                        stamp=max(stamp,parsed.timestamp())
                    except ValueError: pass
                payload=record.get("payload") or {}
                bundle=payload.get("sample_bundle") or {}
                title=record.get("display_name") or record.get("sample_label") or bundle.get("name") or Path(record.get("sample_folder") or "Analito").name
                if "/" in str(title): title=Path(str(title)).name
                rows.append({"kind":kind,"id":rid,"title":title,
                             "reference":record.get("reference_name") or (payload.get("reference_bundle") or {}).get("name") or "Referencia",
                             "project":record.get("project_name") or "",
                             "percent":result.get("result_percent"),"timestamp":stamp,
                             "conditions":record.get("conditions_text") or "",
                             "pinned":bool(record.get("pinned")),"notebook":kind in ("project","analysis")})
        return sorted(rows,key=lambda r:(r["timestamp"],r["id"]),reverse=True)

    def open_saved_notebook(self,kind,record_id):
        if kind not in ("analysis","project") or not str(record_id).isdigit():
            return {"error":"Identificador de análisis inválido."}
        root=(APP_DIR/"Notebooks_Wolfram").resolve()
        manifest_path=root/"indice.json"
        manifest=_read_json(manifest_path,{"format_version":2,"records":{},"errors":[]})
        key=kind+"-"+str(record_id)
        entry=manifest.get("records",{}).get(key,{})
        record=self.get_saved_analysis(kind,record_id)
        if not record: return {"error":"No encontré el análisis guardado."}
        digest=_notebook_digest(record)
        name=entry.get("file")
        path=(root/name).resolve() if name else None
        if not path or path.parent!=root or not path.is_file() or entry.get("digest")!=digest:
            try:
                payload=copy.deepcopy(record.get("payload") or {})
                result=record.get("result") or {}
                payload["datasets"]=copy.deepcopy(record.get("datasets") or {})
                title=(payload.get("sample_bundle") or {}).get("name") or "Analito"
                safe=re.sub(r"[^\w.-]+","_",str(title),flags=re.UNICODE).strip("._")[:70] or "Analito"
                payload.setdefault("sample_name",title)
                payload=_recover_notebook_sources(payload)
                prepared=prepare_notebook_payload(payload,result)
                modes={role:("espectros" if (prepared.get(role+"_bundle") or {}).get("links") else "puntos procesados") for role in ("reference","sample")}
                notebook=PLQYNotebookAgent.create(prepared,result,safe)
                root.mkdir(parents=True,exist_ok=True)
                path=root/(safe+"_"+key+".nb")
                temp=path.with_suffix(".nb.tmp")
                temp.write_text(notebook,encoding="utf-8"); temp.replace(path)
                manifest.setdefault("records",{})[key]={"file":path.name,"digest":digest,"data":modes,"result_percent":result.get("result_percent")}
                _write_json(manifest_path,manifest)
            except Exception as exc: return {"error":f"No pude generar el cuaderno: {exc}"}
        if path.parent!=root or path.suffix!=".nb":
            return {"error":"Ruta de cuaderno inválida."}
        try:
            subprocess.Popen(["xdg-open",str(path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            return {"ok":True}
        except OSError as exc: return {"error":str(exc)}

    def home_catalog(self):
        """Catálogo compacto para la pantalla inicial."""
        references=[{"kind":"reference","id":str(r.get("id")),"title":r.get("name") or "Referencia",
                     "notes":r.get("notes") or "","pinned":bool(r.get("pinned")),
                     "standard":bool(r.get("standard")),"species":r.get("species") or "",
                     "slope":(r.get("fit") or {}).get("slope"),"r2":(r.get("fit") or {}).get("r2")}
                    for r in self.references()]
        studies=[{"kind":"study","id":str(p.get("id")),"title":p.get("name") or "Proyecto",
                  "notes":p.get("notes") or "","pinned":bool(p.get("pinned")),
                  "samples":p.get("samples") or [],"measurements":p.get("measurements") or [],
                  "updated_at":p.get("updated_at") or ""} for p in self.measurement_projects()]
        analyses=self.recent_analyses()
        linked={str(m.get("source_project_id")) for study in studies for m in study["measurements"]}
        unfiled=[a for a in analyses if a["kind"]=="project" and a["id"] not in linked]
        if unfiled:
            studies.append({"kind":"unfiled","id":"unfiled","title":"Sin carpeta",
                            "notes":"Mediciones guardadas sin proyecto contenedor.","pinned":False,
                            "samples":[{"id":a["id"],"name":a["title"],"kind":"series"} for a in unfiled],
                            "measurements":[{"sample_id":a["id"],"source_project_id":a["id"]} for a in unfiled]})
        return {"analyses":analyses,"references":references,"studies":studies}

    def manage_home_item(self,kind,record_id,action,updates=None):
        updates=updates or {}
        if kind=="study":
            if action=="delete": out=self.delete_measurement_project(record_id)
            elif action in ("edit","pin"):
                study_updates=dict(updates)
                if "title" in study_updates: study_updates["name"]=study_updates.pop("title")
                out=self.update_measurement_project(record_id,study_updates)
            else: return {"error":"Acción inválida."}
        elif kind=="session":
            record=self.get_last_session()
            if not record or str(record.get("id"))!=str(record_id): return {"error":"La sesión ya no existe."}
            if action=="delete": SESSION_FILE.unlink(missing_ok=True); return {"ok":True}
            if action not in ("edit","pin"): return {"error":"Acción inválida."}
            if "pinned" in updates: record["pinned"]=bool(updates["pinned"])
            if "title" in updates:
                if not str(updates["title"]).strip(): return {"error":"Escribe un nombre."}
                record["display_name"]=str(updates["title"]).strip()
            _write_json(SESSION_FILE,record)
            return {"ok":True}
        elif kind in ("reference","project","analysis"):
            if action=="delete": out=self.delete_saved_record(kind,record_id)
            elif action in ("edit","pin"):
                changes={}
                if "pinned" in updates: changes["pinned"]=bool(updates["pinned"])
                if "title" in updates: changes["name" if kind=="reference" else "display_name"]=str(updates["title"]).strip()
                if "notes" in updates and kind=="reference": changes["notes"]=str(updates["notes"])
                out=self.update_saved_record(kind,record_id,changes)
            else: return {"error":"Acción inválida."}
        else: return {"error":"Tipo de registro inválido."}
        return {"error":out["error"]} if out.get("error") else {"ok":True}

    def get_home_reference(self,record_id):
        return next((r for r in self.references() if str(r.get("id"))==str(record_id)),None)

    def get_saved_analysis(self,kind,record_id):
        records=self.projects() if kind=="project" else self.analyses() if kind=="analysis" else [self.get_last_session() or {}] if kind=="session" else []
        return next((r for r in records if str(r.get("id"))==str(record_id)),None)

    def get_last_session(self): return _read_json(SESSION_FILE,None)

    def save_last_session(self,record):
        if not isinstance(record,dict) or not record.get("result") or not record.get("payload"):
            return {"error":"La sesión no contiene un análisis que pueda restaurarse."}
        record["session_version"]=1
        existing=_read_json(SESSION_FILE,None)
        if isinstance(existing,dict):
            old={k:v for k,v in existing.items() if k!="updated_at"}
            new={k:v for k,v in record.items() if k!="updated_at"}
            if old==new: return {"ok":True,"updated_at":existing.get("updated_at")}
        record["updated_at"]=time.strftime("%Y-%m-%dT%H:%M:%S")
        _write_json(SESSION_FILE,record)
        return {"ok":True,"updated_at":record["updated_at"]}

    def measurement_projects(self): return _read_json(MEASUREMENT_PROJECT_FILE,[])

    def save_measurement_project(self,record):
        records=self.measurement_projects()
        project_id=str(record.get("id") or int(time.time()*1000))
        record["id"]=project_id
        now=time.strftime("%Y-%m-%dT%H:%M:%S")
        record["updated_at"]=now
        existing=next((i for i,p in enumerate(records) if str(p.get("id"))==project_id),None)
        if existing is None:
            record["created_at"]=record.get("created_at") or now
            record.setdefault("samples",[]); record.setdefault("measurements",[])
            records.insert(0,record)
        else:
            record["created_at"]=records[existing].get("created_at",now)
            record.setdefault("samples",records[existing].get("samples",[]))
            record.setdefault("measurements",records[existing].get("measurements",[]))
            records[existing]=record
        _write_json(MEASUREMENT_PROJECT_FILE,records)
        return {"measurement_projects":records,"project":record}

    def add_measurement_to_project(self,project_id,link):
        records=self.measurement_projects()
        project=next((p for p in records if str(p.get("id"))==str(project_id)),None)
        if project is None: return {"error":"No encontré el proyecto de mediciones."}
        source_id=str(link.get("source_project_id", ""))
        if not source_id: return {"error":"Guarda primero la medición completa."}
        samples=project.setdefault("samples",[])
        relation=link.get("relation")
        sample_id=str(link.get("sample_id") or int(time.time()*1000))
        if relation=="time_series":
            sample=next((s for s in samples if str(s.get("id"))==sample_id),None)
            if sample is None:
                name=link.get("sample_name","").strip()
                if not name: return {"error":"Escribe el nombre de la muestra para la serie."}
                sample={"id":sample_id,"name":name,"kind":"series"}; samples.append(sample)
        elif relation=="daughter":
            parent_id=str(link.get("parent_id", ""))
            parent=next((s for s in samples if str(s.get("id"))==parent_id and s.get("kind")=="parent"),None)
            if parent_id=="new":
                parent_name=link.get("new_parent_name","").strip()
                if not parent_name: return {"error":"Escribe el nombre de la muestra padre."}
                parent_id=str(int(time.time()*1000))+"-parent"
                parent={"id":parent_id,"name":parent_name,"kind":"parent"}; samples.append(parent)
            if parent is None: return {"error":"Elige una muestra padre registrada en este proyecto."}
            daughter_name=link.get("daughter_name","").strip()
            if not daughter_name: return {"error":"Escribe el nombre de la muestra hija."}
            sample=next((s for s in samples if str(s.get("id"))==sample_id),None)
            if sample is None:
                sample={"id":sample_id,"name":daughter_name,"kind":"daughter","parent_id":parent_id}
                samples.append(sample)
            else:
                sample.update({"name":daughter_name,"kind":"daughter","parent_id":parent_id})
        else: return {"error":"Elige si es una medición temporal o una muestra hija."}
        measurement={"source_project_id":source_id,"sample_id":sample_id,"relation":relation,
                     "label":link.get("label","").strip(),"saved_at":time.strftime("%Y-%m-%dT%H:%M:%S")}
        if relation=="daughter": measurement["parent_id"]=parent_id
        project.setdefault("measurements",[]).append(measurement)
        project["updated_at"]=time.strftime("%Y-%m-%dT%H:%M:%S")
        _write_json(MEASUREMENT_PROJECT_FILE,records)
        return {"measurement_projects":records,"project":project}

    def update_measurement_project(self,project_id,updates):
        records=self.measurement_projects()
        project=next((p for p in records if str(p.get("id"))==str(project_id)),None)
        if project is None: return {"error":"No encontré el proyecto que intentas editar."}
        name=str(updates.get("name",project.get("name",""))).strip()
        if not name: return {"error":"El nombre del proyecto no puede quedar vacío."}
        project["name"]=name; project["notes"]=str(updates.get("notes",project.get("notes",""))).strip()
        if "pinned" in updates: project["pinned"]=bool(updates["pinned"])
        project["updated_at"]=time.strftime("%Y-%m-%dT%H:%M:%S")
        _write_json(MEASUREMENT_PROJECT_FILE,records)
        return {"measurement_projects":records,"project":project}

    def delete_measurement_project(self,project_id):
        records=[p for p in self.measurement_projects() if str(p.get("id"))!=str(project_id)]
        if len(records)==len(self.measurement_projects()): return {"error":"No encontré el proyecto de mediciones."}
        _write_json(MEASUREMENT_PROJECT_FILE,records)
        return {"measurement_projects":records}

    def get_project(self,project_id):
        return next((p for p in self.projects() if str(p.get("id"))==str(project_id)),None)

    def save_project(self,record):
        projects=self.projects()
        project_id=str(record.get("id") or int(time.time()*1000))
        record["id"]=project_id
        record["updated_at"]=time.strftime("%Y-%m-%dT%H:%M:%S")
        existing=next((i for i,p in enumerate(projects) if str(p.get("id"))==project_id),None)
        if existing is None:
            record["created_at"]=record.get("created_at") or record["updated_at"]
            projects.insert(0,record)
        else:
            record["created_at"]=projects[existing].get("created_at",record["updated_at"])
            projects[existing]=record
        _write_json(PROJECT_FILE,projects)
        return {"projects":projects,"project":record}

    def save_comparison(self,record):
        records=self.comparisons()
        record["id"]=str(record.get("id") or int(time.time()*1000))
        record["saved_at"]=record.get("saved_at") or time.strftime("%Y-%m-%dT%H:%M:%S")
        records.insert(0,record)
        _write_json(DATA_DIR/"comparisons.json",records)
        return {"comparisons":records,"comparison":record}

    def save_reference(self,record):
        refs=self.references(); record["id"]=str(int(time.time()*1000)); refs.insert(0,record)
        _write_json(REFERENCE_FILE,refs)
        return {"references":refs}

    def delete_saved_record(self,kind,record_id):
        if kind=="sample":
            projects=self.projects(); analyses=self.analyses()
            sample=next((r for r in projects+analyses if str(r.get("id"))==str(record_id)),None)
            if sample is None: return {"error":"No encontré el analito que intentas eliminar."}
            folder=sample.get("sample_folder") or sample.get("payload",{}).get("sample_bundle",{}).get("path")
            def same_sample(record):
                other=record.get("sample_folder") or record.get("payload",{}).get("sample_bundle",{}).get("path")
                return bool(folder and other==folder) or (not folder and str(record.get("id"))==str(record_id))
            removed_project_ids={str(r.get("id")) for r in projects if same_sample(r)}
            projects=[r for r in projects if not same_sample(r)]
            analyses=[r for r in analyses if not same_sample(r)]
            _write_json(PROJECT_FILE,projects)
            _write_json(DATA_DIR/"analyses.json",analyses)
            if removed_project_ids:
                measurements=self.measurement_projects(); changed=False
                for study in measurements:
                    before=len(study.get("measurements",[]))
                    study["measurements"]=[m for m in study.get("measurements",[]) if str(m.get("source_project_id")) not in removed_project_ids]
                    changed|=len(study["measurements"])!=before
                if changed: _write_json(MEASUREMENT_PROJECT_FILE,measurements)
            return {"projects":projects,"analyses":analyses}
        if kind=="reference": path=REFERENCE_FILE; records=self.references(); key="references"
        elif kind=="project": path=PROJECT_FILE; records=self.projects(); key="projects"
        elif kind=="analysis": path=DATA_DIR/"analyses.json"; records=self.analyses(); key="analyses"
        elif kind=="comparison": path=DATA_DIR/"comparisons.json"; records=self.comparisons(); key="comparisons"
        else: return {"error":"Tipo de registro desconocido."}
        kept=[r for r in records if str(r.get("id"))!=str(record_id)]
        if len(kept)==len(records): return {"error":"No encontré el registro que intentas eliminar."}
        _write_json(path,kept)
        if kind=="project":
            measurements=self.measurement_projects(); changed=False
            for study in measurements:
                before=len(study.get("measurements",[]))
                study["measurements"]=[m for m in study.get("measurements",[]) if str(m.get("source_project_id"))!=str(record_id)]
                changed|=len(study["measurements"])!=before
            if changed: _write_json(MEASUREMENT_PROJECT_FILE,measurements)
        return {key:kept}

    def update_saved_record(self,kind,record_id,updates):
        if kind=="reference":
            path=REFERENCE_FILE; records=self.references(); allowed={"name","nickname","notes","pinned"}
        elif kind=="project":
            path=PROJECT_FILE; records=self.projects(); allowed={"project_name","nickname","pinned","display_name"}
        elif kind in ("analysis","sample"):
            path=DATA_DIR/"analyses.json"; records=self.analyses()
            allowed={"project_name","nickname","pinned","display_name"} if kind=="analysis" else {"sample_label"}
        elif kind=="comparison":
            path=DATA_DIR/"comparisons.json"; records=self.comparisons(); allowed={"project_name","nickname","notes","graph_options"}
        else: return {"error":"Tipo de registro desconocido."}
        record=next((r for r in records if str(r.get("id"))==str(record_id)),None)
        if record is None: return {"error":"No encontré el registro que intentas editar."}
        changes={k:v for k,v in updates.items() if k in allowed}
        required="name" if kind=="reference" else "sample_label" if kind=="sample" else "project_name"
        if not str(changes.get(required,record.get(required,""))).strip(): return {"error":"El nombre del registro no puede quedar vacío."}
        if kind=="sample":
            folder=record.get("sample_folder")
            for item in records:
                if item.get("sample_folder")==folder: item.update(changes)
        else: record.update(changes)
        _write_json(path,records)
        if kind=="reference": return {"references":records}
        if kind=="project": return {"projects":records}
        if kind=="comparison": return {"comparisons":records}
        return {"analyses":records}

    def open_folder(self,path_text):
        try:
            path=Path(path_text).expanduser().resolve()
            if not path.is_dir(): return {"error":"La carpeta guardada ya no está disponible."}
            subprocess.Popen(["xdg-open",str(path)])
            return {"ok":True}
        except Exception as exc: return {"error":str(exc)}

    def fit_bundle(self,bundle,payload):
        lam=float(payload["lambda_ex"]); lo=float(payload["lambda0"]); hi=float(payload["lambdaf"])
        uv_blank=bundle.get("uv_blank") or (_source_curve(bundle.get("uv_blank_source")) if bundle.get("uv_blank_source") else [])
        pl_blank=bundle.get("pl_blank") or (_source_curve(bundle.get("pl_blank_source")) if bundle.get("pl_blank_source") else [])
        blank_a=_interp(uv_blank,lam) if uv_blank else 0.0
        points=[]
        for item in bundle.get("links",[]):
            uv_curve=item.get("uv") or (_source_curve(item.get("uv_source")) if item.get("uv_source") else [])
            pl_curve=item.get("pl") or (_source_curve(item.get("pl_source")) if item.get("pl_source") else [])
            if not uv_curve or not pl_curve: raise ValueError(f"No hay curvas ni archivos fuente válidos para {item.get('label','un punto')}.")
            absorbance=_interp(uv_curve,lam)-blank_a
            area=_integrate(pl_curve,lo,hi,pl_blank)
            points.append({"label":item["label"],"absorbance":absorbance,"area":area})
        if len(points)<2: raise ValueError("Se requieren al menos dos pares UV‑Vis/PL vinculados.")
        return points,_fit(points,bool(payload.get("origin")))

    def fit_reference(self,payload):
        try:
            points,fit=self.fit_bundle(payload["bundle"],payload)
            return {"points":points,"fit":fit}
        except Exception as exc: return {"error":str(exc)}

    def analyze(self,payload):
        try:
            if payload.get("method")=="absolute": raise ValueError("El método absoluto aún requiere definir geometría y correcciones de esfera integradora.")
            lam=float(payload["lambda_ex"]); lo=float(payload["lambda0"]); hi=float(payload["lambdaf"])
            if payload.get("reference_fit_override"):
                fr=payload["reference_fit_override"]
                ref=payload.get("reference_points_override",[])
            else:
                ref,fr=self.fit_bundle(payload["reference_bundle"],payload)
            sample,fx=self.fit_bundle(payload["sample_bundle"],payload)
            phi=float(payload["phi_reference"])/100; nx=float(payload["n_sample"]); nr=float(payload["n_reference"])
            if nx<=0 or nr<=0 or phi<0 or fr["slope"]==0: raise ValueError("Revisa φr, los índices de refracción y la pendiente de referencia.")
            result=100*phi*(fx["slope"]/fr["slope"])*(nx/nr)**2
            xr=(min(p["absorbance"] for p in ref),max(p["absorbance"] for p in ref)); xs=(min(p["absorbance"] for p in sample),max(p["absorbance"] for p in sample))
            return {"result_percent":result,"reference_fit":fr,"sample_fit":fx,"reference_points":ref,"sample_points":sample,
                    "outside_reference_range":xs[0]<xr[0] or xs[1]>xr[1],"conditions":{"lambda_ex":lam,"lambda0":lo,"lambdaf":hi,"origin":bool(payload.get("origin")),"n_sample":nx,"n_reference":nr,"phi_reference_percent":phi*100}}
        except Exception as exc: return {"error":str(exc)}

    def save_analysis(self,record):
        records=self.analyses(); record["id"]=str(int(time.time()*1000)); records.insert(0,record)
        _write_json(DATA_DIR/"analyses.json",records)
        return {"analyses":records}

    def export_analysis(self,payload,result,format_name,output_path=None):
        sample_bundle=payload.get("sample_bundle",{}) or {}
        raw_name=(payload.get("sample_name") or sample_bundle.get("name") or Path(sample_bundle.get("path") or "PLQY").name or "PLQY").strip()
        name=re.sub(r"[^\w.-]+","_",raw_name,flags=re.UNICODE).strip("._") or "PLQY"
        ext={"csv":".csv","nb":".nb"}.get(format_name)
        if ext is None: return {"error":"Formato de exportación no disponible."}
        if not output_path: return {"error":"Elige la ubicación y el nombre del archivo antes de exportar."}
        path=Path(output_path).expanduser()
        if path.suffix.lower()!=ext: path=path.with_suffix(ext)
        path.parent.mkdir(parents=True,exist_ok=True)
        if format_name=="csv":
            with path.open("w",encoding="utf-8-sig",newline="") as f:
                writer=csv.writer(f); writer.writerow(["Serie","Punto","Absorbancia (λex)","Área PL integrada"])
                for serie,key in (("Referencia","reference_points"),("Analito","sample_points")):
                    for point in result[key]: writer.writerow([serie,point["label"],point["absorbance"],point["area"]])
                writer.writerow([]); writer.writerow(["PLQY analito (%)",result["result_percent"]])
                writer.writerow(["Pendiente referencia",result["reference_fit"]["slope"]]); writer.writerow(["Intercepto y(0) referencia",result["reference_fit"]["y0"]]); writer.writerow(["R² referencia",result["reference_fit"]["r2"]])
                writer.writerow(["Pendiente analito",result["sample_fit"]["slope"]]); writer.writerow(["Intercepto y(0) analito",result["sample_fit"]["y0"]]); writer.writerow(["R² analito",result["sample_fit"]["r2"]])
            return {"path":str(path)}
        payload=_recover_notebook_sources(copy.deepcopy(payload))
        notebook=PLQYNotebookAgent.create(payload,result,name)
        path.write_text(notebook,encoding="utf-8")
        return {"path":str(path)}

def _notebook_digest(record):
    values=[2,record.get("payload") or {},record.get("result") or {},record.get("datasets")]
    return hashlib.sha256(json.dumps(values,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def _wl_string(text): return str(text).replace("\\","\\\\").replace('"','\\"').replace("\n"," ")
def _wl_num(value):
    number=float(value)
    if not math.isfinite(number): raise ValueError("Valor no finito en el cuaderno.")
    if number.is_integer(): return str(int(number))
    return repr(number).replace("e","*^")
def _wl_points(items): return "{"+",".join("{"+_wl_num(p["absorbance"])+","+_wl_num(p["area"])+"}" for p in items)+"}"
def _notebook_output(result,payload):
    ref=result["reference_points"]; sample=result["sample_points"]
    xr=(min(p["absorbance"] for p in ref),max(p["absorbance"] for p in ref)); xs=(min(p["absorbance"] for p in sample),max(p["absorbance"] for p in sample))
    def line(fit,limits): return "{{"+_wl_num(limits[0])+","+_wl_num(fit["slope"]*limits[0]+fit["intercept"])+"},{"+_wl_num(limits[1])+","+_wl_num(fit["slope"]*limits[1]+fit["intercept"])+"}}"
    x_label="Abs. a "+_wl_num(payload.get("lambda_ex",400))+" nm"
    return ("GraphicsBox[{{RGBColor[0.24,0.6,0.8],PointSize[0.018],PointBox["+_wl_points(sample)+"]},"
            "{RGBColor[0.95,0.627,0.1425],PointSize[0.018],PointBox["+_wl_points(ref)+"]},"
            "{RGBColor[0.24,0.6,0.8],AbsoluteThickness[2],LineBox["+line(result["sample_fit"],(min(xr[0],xs[0]),max(xr[1],xs[1])))+"]},"
            "{RGBColor[0.95,0.627,0.1425],AbsoluteThickness[2],LineBox["+line(result["reference_fit"],(min(xr[0],xs[0]),max(xr[1],xs[1])))+"]}},"
            "Axes->False,Frame->True,FrameStyle->Directive[Black,Thick,12],FrameLabel->{"+_wl_quote(x_label)+","+_wl_quote("\\!\\(\\*SubscriptBox[\\(Intensidad\\), \\(PL\\)]\\)")+"},"
            "LabelStyle->Directive[Bold],PlotRange->All,ImageSize->Medium,PlotLabel->"+_wl_quote("PLQY relativo: "+payload.get("project_name","Análisis"))+"]")

def _wl_quote(value): return '"'+_wl_string(value)+'"'

def _notebook_text_cell(text,style="Text"):
    quoted='"'+str(text).replace("\\","\\\\").replace('"','\\"').replace("\n","\\n")+'"'
    return ("Cell["+quoted+","+_wl_quote(style)+
            ',CellGroupingRules->{"GroupTogetherGrouping",10000.},ExpressionUUID->'+_wl_quote(str(uuid.uuid4()))+"]")

def _notebook_code_cell(source,label):
    # Keep Wolfram operators and named pattern blanks intact in RowBox.
    # Splitting ===, =!=, :>, /; or name_ into characters changes their
    # meaning when Mathematica reconstructs the input expression.
    token_pattern=re.compile(r'"(?:\\.|[^"\\])*"|[A-Za-z$][A-Za-z0-9$`]*(?:___|__|_\.|_[A-Za-z$][A-Za-z0-9$`]*|_)?|(?:\d+(?:\.\d*)?|\.\d+)(?:`(?:\d+(?:\.\d*)?)?)?(?:\*\^[+-]?\d+)?|===|=!=|:=|:>|/;|;;|->|==|<=|>=|!=|&&|\|\||<>|//\.|/\.|\.\.|@@@|@@|/@|\[\[|\+\+|--|\s+|.',re.S)
    tokens=token_pattern.findall(source.strip())
    pairs={"[":"]","[[":"]]","{":"}","(":")"}
    def atom_box(token):
        return '"\\[IndentingNewLine]"' if "\n" in token else '" "' if token.isspace() else _wl_quote(token)
    def parse_group(pos,opening,prefix=None):
        closing=pairs[opening]; elements=[]; current=[]
        def boxed_element(items):
            items=list(items)
            while items and items[0]=='" "': items.pop(0)
            while items and items[-1]=='" "': items.pop()
            return 'RowBox[{'+",".join(items)+'}]'
        while pos<len(tokens):
            token=tokens[pos]
            if token==closing:
                if current: elements.append(boxed_element(current))
                if opening=="{" and not elements:
                    return 'RowBox[{"{","}"}]',pos+1
                inner='RowBox[{'+",".join(elements)+'}]'
                if opening=="[[":
                    part='RowBox[{"[",'+inner+',"]"}]'
                    return 'RowBox[{'+(prefix+"," if prefix else '')+'"[",'+part+',"]"}]',pos+1
                return 'RowBox[{'+(prefix+"," if prefix else '')+_wl_quote(opening)+","+inner+","+_wl_quote(token)+"}]",pos+1
            if opening=="[[" and token=="]" and pos+1<len(tokens) and tokens[pos+1]=="]":
                if current: elements.append(boxed_element(current))
                inner='RowBox[{'+",".join(elements)+'}]'
                part='RowBox[{"[",'+inner+',"]"}]'
                return 'RowBox[{'+(prefix+"," if prefix else '')+'"[",'+part+',"]"}]',pos+2
            if token=="," :
                elements.append(boxed_element(current) if current else 'RowBox[{}]')
                elements.append(_wl_quote(token)); current=[]; pos+=1; continue
            if token in pairs:
                child_prefix=None
                if current and pos>0 and (re.fullmatch(r'[A-Za-z$][A-Za-z0-9$`]*(?:___|__|_\.|_[A-Za-z$][A-Za-z0-9$`]*|_)?',tokens[pos-1]) or tokens[pos-1] in ("#","##","]","}",")")):
                    child_prefix=current.pop()
                nested,pos=parse_group(pos+1,token,child_prefix); current.append(nested); continue
            if token in ("]","}",")"):
                raise ValueError(f"Corchete de Wolfram sin pareja en el código exportado: {token}")
            current.append(atom_box(token)); pos+=1
        raise ValueError(f"Falta cerrar {closing} en el código exportado")
    boxes=[]; pos=0
    while pos<len(tokens):
        token=tokens[pos]
        if token in pairs:
            prefix=None
            if boxes and pos>0 and (re.fullmatch(r'[A-Za-z$][A-Za-z0-9$`]*(?:___|__|_\.|_[A-Za-z$][A-Za-z0-9$`]*|_)?',tokens[pos-1]) or tokens[pos-1] in ("#","##","]","}",")")):
                prefix=boxes.pop()
            nested,pos=parse_group(pos+1,token,prefix); boxes.append(nested)
        elif token in ("]","}",")"):
            raise ValueError(f"Corchete de Wolfram sin pareja en el código exportado: {token}")
        else:
            boxes.append(atom_box(token)); pos+=1
    rowbox='RowBox[{'+",".join(boxes)+'}]'
    return 'Cell[BoxData['+rowbox+'],"Input",CellGroupingRules->{"GroupTogetherGrouping",10000.},CellLabel->'+_wl_quote(f"In[{label}]:=")+',ExpressionUUID->'+_wl_quote(str(uuid.uuid4()))+']'

def _notebook_subsection(title,cells,style="Subsection"):
    return 'Cell[CellGroupData[{'+_notebook_text_cell(title,style)+","+",".join(cells)+'},Open],ExpressionUUID->'+_wl_quote(str(uuid.uuid4()))+']'

def _notebook_raw_points(items):
    return "{"+",".join("{"+_wl_num(point[0])+","+_wl_num(point[1])+"}" for point in items)+"}"

def _notebook_import_format(source,instrument=None):
    if instrument=="Cary 5000": return "CSV"
    if instrument=="StellarNet": return "Table"
    extension=str(source.get("extension") or Path(source.get("path","file.csv")).suffix).lower()
    return "TSV" if extension in (".tsv",) else "Table" if extension in (".ssm",".smm",".txt") else "CSV"

def _notebook_import_source(source,raw_hint,label,import_cache,instrument=None):
    """Importa cada archivo una vez y devuelve el símbolo raw reutilizable."""
    if not (source and source.get("path") and Path(source["path"]).is_file()):
        return None,[],label,False
    fmt=_notebook_import_format(source,instrument)
    key=(str(Path(source["path"]).resolve()),fmt)
    if key in import_cache: return import_cache[key],[],label,True
    raw=raw_hint
    import_cache[key]=raw
    cell=_notebook_code_cell(f"{raw} = Import["+_wl_quote(source["path"])+f", {_wl_quote(fmt)}];",label)
    return raw,[cell],label+1,True

def _notebook_find_pl_blank(bundle):
    """Encuentra un único blanco PL StellarNet con nombre A0, Hex, Blank o Blanco."""
    current=bundle.get("pl_blank_source") or {}
    if current.get("path") and Path(current["path"]).is_file():
        return current
    root=Path(bundle.get("path") or "")
    if not root.is_dir():
        return {}
    target=bundle.get("pl_blank") or []
    if not target:
        return {}
    candidates=[]
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in (".ssm", ".smm", ".txt"):
            continue
        stem=path.stem
        if re.search(r"(^|[^A-Za-z0-9])(?:blank|blanco)([^A-Za-z0-9]|$)", stem, re.I):
            priority=0
        elif re.match(r"^A0(?:$|[-_. ])", stem, re.I) and "pl" in stem.lower() and "hex" in stem.lower():
            priority=1
        elif re.match(r"^A0(?:$|[-_. ])", stem, re.I) and "hex" in stem.lower():
            priority=2
        elif re.match(r"^A0(?:$|[-_. ])", stem, re.I):
            priority=3
        elif re.search(r"(^|[-_. ])Hex(?:$|[-_. ])", stem, re.I):
            priority=4
        else:
            continue
        matches=False
        if target:
            try:
                points=[]
                for line in path.read_text(errors="ignore").splitlines()[2:]:
                    fields=line.split()
                    if len(fields)<2: continue
                    try: points.append((float(fields[0]),float(fields[1].replace("E","e"))))
                    except ValueError: continue
                if len(points)==len(target):
                    probes=sorted(set((0,1,len(target)//4,len(target)//2,3*len(target)//4,len(target)-1)))
                    matches=all(math.isclose(points[k][0],float(target[k][0]),rel_tol=1e-9,abs_tol=1e-7) and math.isclose(points[k][1],float(target[k][1]),rel_tol=1e-9,abs_tol=1e-6) for k in probes)
            except (OSError,IndexError,TypeError,ValueError):
                matches=False
        if matches: candidates.append((priority, path.name.lower(), path))
    if not candidates:
        return {}
    path=sorted(candidates)[0][2]
    return {"path":str(path.resolve()), "extension":path.suffix.lower(), "x_column":0, "y_column":1}

def _notebook_find_uv_blank(bundle):
    """Resuelve el blanco UV declarado a un archivo y a su par de columnas."""
    current=bundle.get("uv_blank_source") or {}
    if current.get("path") and Path(current["path"]).is_file():
        return current
    target=sorted(bundle.get("uv_blank") or [],key=lambda point:float(point[0]))
    if not target:
        return {}
    root=Path(bundle.get("path") or "")
    if not root.is_dir():
        return {}
    candidates={}
    for item in bundle.get("links",[]) or []:
        src=item.get("uv_source") or {}
        if src.get("path") and Path(src["path"]).is_file(): candidates[str(Path(src["path"]).resolve())]=Path(src["path"])
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in (".csv", ".tsv", ".txt"):
            candidates[str(path.resolve())]=path
    probes=range(len(target))
    for path in candidates.values():
        try:
            content=path.read_text(encoding="utf-8-sig",errors="ignore")
            first=next((line for line in content.splitlines() if line.strip()),"")
            delimiter="\t" if "\t" in first else ";" if first.count(";")>first.count(",") else ","
            rows=list(csv.reader(content.splitlines(),delimiter=delimiter))
            if len(rows)<3: continue
            width=max(map(len,rows))
            numeric_rows=rows[2:]
            pairs=[]
            for x_col in range(width):
                for y_col in range(width):
                    if x_col==y_col: continue
                    points=[]
                    for row in numeric_rows:
                        if max(x_col,y_col)>=len(row): continue
                        try:
                            x=float(row[x_col].strip().replace("E","e")); y=float(row[y_col].strip().replace("E","e"))
                            if math.isfinite(x) and math.isfinite(y): points.append((x,y))
                        except ValueError: continue
                    if len(points)==len(target):
                        points.sort(key=lambda point:point[0])
                        if all(math.isclose(points[k][0],float(target[k][0]),rel_tol=1e-9,abs_tol=1e-7) and math.isclose(points[k][1],float(target[k][1]),rel_tol=1e-9,abs_tol=1e-7) for k in probes):
                            pairs.append((x_col,y_col))
                if pairs:
                    break
            if pairs:
                x_col,y_col=sorted(pairs,key=lambda pair:(pair!=(0,1),pair))[0]
                return {"path":str(path.resolve()),"extension":path.suffix.lower(),"x_column":x_col,"y_column":y_col}
        except (OSError,UnicodeError):
            continue
    return {}

def _validate_notebook_sources(payload):
    """Evita exportar notebooks que sustituyan los espectros por listas incrustadas."""
    for role,label in (("reference_bundle","referencia"),("sample_bundle","analito")):
        bundle=payload.get(role) or {}
        links=bundle.get("links") or []
        if len(links)<2:
            raise ValueError(f"El conjunto de {label} necesita al menos dos pares vinculados para exportar a Mathematica.")
        for index,item in enumerate(links,1):
            for key,technique in (("uv_source","UV-Vis"),("pl_source","PL")):
                source=item.get(key) or {}
                path=Path(source.get("path") or "")
                if not path.is_file():
                    raise ValueError(f"El par {index} de {label} no tiene un archivo fuente {technique} disponible. No se exportaron datos copiados.")
        if bundle.get("uv_blank") and not _notebook_find_uv_blank(bundle).get("path"):
            raise ValueError(f"El blanco UV-Vis de {label} no tiene un archivo original asociado.")
        if bundle.get("pl_blank") and not _notebook_find_pl_blank(bundle).get("path"):
            raise ValueError(f"El blanco PL de {label} no tiene un archivo original asociado.")

def _same_source_points(candidate,target):
    try:
        left=sorted((float(x),float(y)) for x,y in candidate)
        right=sorted((float(x),float(y)) for x,y in target)
        if len(left)!=len(right) or len(left)<3: return False
        return all(math.isclose(a[0],b[0],rel_tol=1e-9,abs_tol=1e-7) and math.isclose(a[1],b[1],rel_tol=1e-8,abs_tol=1e-7) for a,b in zip(left,right))
    except (TypeError,ValueError,IndexError): return False

def _match_original_source(target,files,technique,instrument):
    try:
        points=tuple((float(x),float(y)) for x,y in target)
        sources=tuple((str(f.get("path") or ""),str(f.get("technique") or "")) for f in files)
        return dict(_match_original_source_cached(points,sources,technique,instrument or ""))
    except (TypeError,ValueError): return {}

@lru_cache(maxsize=512)
def _match_original_source_cached(target,sources,technique,instrument):
    files=[{"path":path,"technique":kind} for path,kind in sources]
    """Recupera archivo y columnas comparando curvas guardadas con lecturas originales."""
    candidates=[f for f in files if str(f.get("path") or "") and (f.get("technique")==technique or f.get("technique")=="Blanco "+technique)]
    prefer=lambda f: 0 if any(token in (Path(f["path"]).stem.lower()) for token in ("a0","hex","blank","blanco")) and technique=="PL" else 1
    candidates.sort(key=prefer)
    for file in candidates:
        path=Path(file["path"]).expanduser()
        if not path.is_file(): continue
        try:
            if technique=="PL":
                points=_source_curve({"path":str(path),"x_column":0,"y_column":1})
                if _same_source_points(points,target):
                    return {"path":str(path.resolve()),"extension":path.suffix.lower(),"x_column":0,"y_column":1}
                continue
            profile=next((e for e in DEFAULT_EQUIPMENTS if instrument in e["name"]),None)
            stat=path.stat()
            table=_read_table_cached(str(path.resolve()),stat.st_mtime_ns,stat.st_size,json.dumps(profile) if profile else "")
            usable=table["usable"]; data=table["data"]
            pairs=[]
            if table.get("layout")=="shared_x":
                xcol=next((j for j in usable if re.search(r"wavelength|longitud|lambda|λ",table["columns"][j],re.I)),usable[0])
                pairs=[(xcol,y) for y in usable if y!=xcol]
            else:
                pairs=[(usable[i],usable[i+1]) for i in range(0,len(usable)-1,2)]
                pairs.extend((x,y) for x in usable for y in usable if x!=y)
            for xcol,ycol in dict.fromkeys(pairs):
                points=[(x,y) for x,y in zip(data[xcol],data[ycol]) if x is not None and y is not None]
                if _same_source_points(points,target):
                    return {"path":str(path.resolve()),"extension":path.suffix.lower(),"x_column":xcol,"y_column":ycol}
        except (OSError,ValueError,IndexError,KeyError):
            continue
    return {}

def _recover_notebook_sources(payload):
    """Enlaza registros antiguos con sus archivos originales sin copiar las listas al notebook."""
    datasets=payload.get("datasets") or {}
    for role in ("reference","sample"):
        bundle=payload.get(role+"_bundle") or {}
        files=(datasets.get(role) or {}).get("files") or []
        for item in bundle.get("links") or []:
            for key,source_key,technique,instrument_key in (("uv","uv_source","UV-Vis","uvvis"),("pl","pl_source","PL","pl")):
                source=item.get(source_key) or {}
                if source.get("path") and Path(source["path"]).is_file(): continue
                found=_match_original_source(item.get(key) or [],files,technique,(payload.get("export_equipment") or {}).get(instrument_key,""))
                if found: item[source_key]=found
        for curve_key,source_key,technique,instrument_key in (("uv_blank","uv_blank_source","UV-Vis","uvvis"),("pl_blank","pl_blank_source","PL","pl")):
            source=bundle.get(source_key) or {}
            if bundle.get(curve_key) and not (source.get("path") and Path(source["path"]).is_file()):
                found=_match_original_source(bundle[curve_key],files,technique,(payload.get("export_equipment") or {}).get(instrument_key,""))
                if found: bundle[source_key]=found
        payload[role+"_bundle"]=bundle
    return payload

def _notebook_solvent(bundle, default="No especificado"):
    clues=[str(bundle.get("name") or ""),str(bundle.get("path") or "")]
    for key in ("pl_blank_source", "uv_blank_source"):
        src=bundle.get(key) or {}
        clues.append(str(src.get("path") or ""))
    clues.append(str(_notebook_find_pl_blank(bundle).get("path") or ""))
    for item in bundle.get("links",[]) or []:
        for key in ("pl_source", "uv_source"):
            clues.append(str((item.get(key) or {}).get("path") or ""))
    text=" ".join(clues).lower()
    if re.search(r"(^|[^a-z])hex(?:ane|ano)?([^a-z]|$)", text):
        return "Hexano"
    if re.search(r"(^|[^a-z])(?:etoh|ethanol|etanol)([^a-z]|$)", text):
        return "Etanol (pureza no especificada)"
    if "rodamina" in text or "rodaminb" in text:
        return "Etanol (pureza no especificada)"
    return default

def _notebook_pretty_reference(name):
    value=str(name or "Referencia").replace("PLQY-", "", 1).replace("RodaminB", "Rodamina B")
    months={"ene":"enero","feb":"febrero","mar":"marzo","abr":"abril","may":"mayo","jun":"junio","jul":"julio","ago":"agosto","sep":"septiembre","oct":"octubre","nov":"noviembre","dic":"diciembre"}
    pattern=re.compile(r"(\d{1,2})(ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic)(\d{2})",re.I)
    def expand(match):
        day,month,year=match.groups()
        return f"{int(day)} de {months[month.lower()]} de 20{year}"
    value=pattern.sub(expand,value)
    value=value.replace("-a-", " al ").replace("-", " ")
    return re.sub(r"\s+", " ", value).strip()

def _notebook_intro_note(payload, reference, sample, ref_bundle, sample_bundle):
    method="indirecto" if payload.get("method") != "absolute" else "absoluto"
    lambda_ex=_wl_num(payload.get("lambda_ex", 400))+" nm"
    ref_solvent=_notebook_solvent(ref_bundle)
    sample_solvent=_notebook_solvent(sample_bundle)
    return "\n".join([
        "Datos PL y UV-Vis para PL QY",
        "método: "+method,
        "",
        "Datos de la referencia:",
        "Nombre del analito: "+_notebook_pretty_reference(reference),
        "Solvente: "+ref_solvent,
        "Excitación PL: "+lambda_ex,
        "",
        "Datos del analito:",
        "Nombre de la muestra: "+str(sample),
        "Solvente: "+sample_solvent,
        "Excitación PL: "+lambda_ex
    ])

def _notebook_measurement_group(role,label,bundle,fallback_points,first_label,import_cache=None,instruments=None):
    """Crea el bloque por muestra con la jerarquía Formatos/Funciones/Especie del cuaderno guía."""
    import_cache=import_cache if import_cache is not None else {}
    links=(bundle.get("links",[]) if isinstance(bundle,dict) else [])
    role_name="Referencia" if role=="Referencia" else "Analito"
    prefix="Ref" if role_name=="Referencia" else "Analito"
    cells=[_notebook_text_cell(bundle.get("metadata") or "Condiciones registradas en el análisis original.")]
    counter=first_label
    cells.append(_notebook_code_cell(f"dir{prefix} = "+_wl_quote(bundle.get("path") or "")+";",counter)); counter+=1
    # -- UV-Vis: datos agrupados por archivo y extracción de pares al estilo Table/DataSelectCol --
    uv_cells=[]; descriptors=[]; uv_groups=[]
    for idx,item in enumerate(links,1):
        src=item.get("uv_source") or {}
        if src.get("path") and Path(src["path"]).is_file():
            key=(str(Path(src["path"]).resolve()),_notebook_import_format(src,(instruments or {}).get("uvvis")))
        else: key=("embedded",idx)
        uv_groups.append((key,idx,item,src))
    uv_sets={}; uv_index=0
    for key in dict.fromkeys(x[0] for x in uv_groups):
        group=[x for x in uv_groups if x[0]==key]
        uv_index+=1; set_var=f"uv{prefix}Set{uv_index}"
        if key[0]=="embedded":
            values=[]
            for _,idx,item,src in group:
                values.append(_notebook_raw_points(item.get("uv") or fallback_points[idx-1].get("uv",[])))
            uv_cells.append(_notebook_code_cell(set_var+" = {"+",".join(values)+"};",counter)); counter+=1
            for j,(_,idx,item,src) in enumerate(group,1):
                descriptors.append({"index":idx,"label":item.get("label") or f"Dilución {idx}","uv":f"{set_var}[[{j}]]","uv_imported":False})
        else:
            src=group[0][3]; raw_hint=f"rawUV{prefix}{uv_index}"
            raw,import_cells,counter,imported=_notebook_import_source(src,raw_hint,counter,import_cache,(instruments or {}).get("uvvis"))
            uv_cells.extend(import_cells)
            if imported:
                pairs=[]
                for _,idx,item,src_i in group:
                    pairs.append("{"+str(int(src_i.get("x_column",0))+1)+","+str(int(src_i.get("y_column",1))+1)+"}")
                pair_list="{"+",".join(pairs)+"}"
                uv_cells.append(_notebook_code_cell(f"{set_var} = Table[DataSelectCol[{raw}, pair[[1]], pair[[2]]], {{pair, {pair_list}}}];",counter)); counter+=1
            else:
                values=[_notebook_raw_points(item.get("uv") or []) for _,_,item,_ in group]
                uv_cells.append(_notebook_code_cell(set_var+" = {"+",".join(values)+"};",counter)); counter+=1
            for j,(_,idx,item,_) in enumerate(group,1):
                descriptors.append({"index":idx,"label":item.get("label") or f"Dilución {idx}","uv":f"{set_var}[[{j}]]","uv_imported":imported})
    descriptors.sort(key=lambda item:item["index"])
    # La plantilla muestra todos los espectros UV-Vis de la muestra en un solo gráfico.
    uv_series_var=f"uvSeries{prefix}"
    if descriptors:
        uv_items="{"+",".join(item["uv"] for item in descriptors)+"}"
        uv_cells.append(_notebook_code_cell(f"{uv_series_var} = {uv_items};",counter)); counter+=1
        uv_cells.append(_notebook_code_cell(f"ListLinePlot[{uv_series_var}, Evaluate[Sequence @@ uvSingleFormat], PlotRange -> All]",counter)); counter+=1
    else:
        uv_cells.append(_notebook_code_cell(f"{uv_series_var} = {{}};",counter)); counter+=1
    if not links:
        uv_cells.append(_notebook_text_cell("No hay curvas UV-Vis vinculadas; se usan los puntos procesados guardados.","Text"))
    cells.append(_notebook_subsection("UV-Vis",uv_cells,"Subsubsection"))
    # -- PL: importación por espectro, transformación DataArrange y previsualización --
    pl_cells=[]
    for idx,item in enumerate(links,1):
        point_label=item.get("label") or f"Dilución {idx}"; var=f"pl{prefix}{idx}"
        src=item.get("pl_source") or {}; raw,import_cells,counter,imported=_notebook_import_source(src,f"rawPL{prefix}{idx}",counter,import_cache,(instruments or {}).get("pl"))
        pl_cells.extend(import_cells)
        if imported:
            pl_cells.append(_notebook_code_cell(f"{var} = DataArrange[{raw}];",counter)); counter+=1
        else:
            fallback=(fallback_points[idx-1].get("pl") if idx<=len(fallback_points) else [])
            pl_cells.append(_notebook_code_cell(f"{var} = "+_notebook_raw_points(item.get("pl") or fallback)+";",counter)); counter+=1
        pl_cells.append(_notebook_text_cell("PL · "+point_label,"Text"))
        descriptor=next((d for d in descriptors if d["index"]==idx),None)
        if descriptor is not None:
            descriptor.update({"pl":var,"pl_imported":imported})
    pl_series_var=f"plSeries{prefix}"
    if descriptors:
        pl_items="{"+",".join(item.get("pl","{}") for item in sorted(descriptors,key=lambda d:d["index"]))+"}"
        pl_cells.append(_notebook_code_cell(f"{pl_series_var} = {pl_items};",counter)); counter+=1
        pl_cells.append(_notebook_code_cell(f"ListLinePlot[{pl_series_var}, Evaluate[Sequence @@ plFormat], PlotRange -> All]",counter)); counter+=1
    else:
        pl_cells.append(_notebook_code_cell(f"{pl_series_var} = {{}};",counter)); counter+=1
    if not links: pl_cells.append(_notebook_text_cell("No hay espectros PL vinculados; se usan los puntos procesados guardados.","Text"))
    cells.append(_notebook_subsection("PL",pl_cells,"Subsubsection"))
    # -- Blancos: se extraen de la misma importación si pertenecen al UV-Vis multicolumna --
    uv_blank_var=f"uvBlanco{prefix}"; pl_blank_var=f"plBlanco{prefix}"
    uv_blank=bundle.get("uv_blank") or []; pl_blank=bundle.get("pl_blank") or []
    uv_blank_cells=[]; pl_blank_cells=[]
    uv_blank_src=_notebook_find_uv_blank(bundle)
    if uv_blank_src and uv_blank_src.get("path") and Path(uv_blank_src["path"]).is_file():
        raw,import_cells,counter,_=_notebook_import_source(uv_blank_src,f"rawUVBlank{prefix}",counter,import_cache,(instruments or {}).get("uvvis")); uv_blank_cells.extend(import_cells)
        uv_blank_cells.append(_notebook_code_cell(f"{uv_blank_var} = DataSelectCol[{raw}, {int(uv_blank_src.get('x_column',0))+1}, {int(uv_blank_src.get('y_column',1))+1}];",counter)); counter+=1
    else:
        uv_blank_var="{}"
        if uv_blank: uv_blank_cells.append(_notebook_text_cell("Blanco UV-Vis declarado, pero no se encontró un archivo de origen coincidente; no se incrustaron puntos.","Text"))
    pl_blank_src=_notebook_find_pl_blank(bundle)
    if pl_blank_src and pl_blank_src.get("path") and Path(pl_blank_src["path"]).is_file():
        raw,import_cells,counter,_=_notebook_import_source(pl_blank_src,f"rawPLBlank{prefix}",counter,import_cache,(instruments or {}).get("pl")); pl_blank_cells.extend(import_cells)
        pl_blank_cells.append(_notebook_code_cell(f"{pl_blank_var} = DataArrange[{raw}];",counter)); counter+=1
    else:
        pl_blank_var="{}"
        if pl_blank: pl_blank_cells.append(_notebook_text_cell("Blanco PL declarado, pero no se encontró un archivo de origen coincidente; no se incrustaron puntos.","Text"))
    if uv_blank_var!="{}": cells.append(_notebook_subsection("Blanco UV-Vis",uv_blank_cells,"Subsubsection"))
    if pl_blank_var!="{}": cells.append(_notebook_subsection("Blanco PL",pl_blank_cells,"Subsubsection"))
    descriptors.sort(key=lambda item:item["index"])
    return _notebook_subsection(role_name,[ _notebook_subsection(label,cells,"Subsection") ],"Subtitle"),counter,descriptors,uv_series_var,pl_series_var,uv_blank_var,pl_blank_var

def prepare_notebook_payload(payload,result):
    """Conserva el orden de los puntos ajustados y usa datos procesados si faltan espectros."""
    payload=copy.deepcopy(payload)
    for role in ("reference","sample"):
        key=role+"_bundle"
        bundle=payload.get(key) or {}
        links=bundle.get("links") or []
        points=result.get(role+"_points") or []
        remaining=list(links); ordered=[]
        for point in points:
            match=next((i for i,item in enumerate(remaining) if item.get("label")==point.get("label")),None)
            if match is None: break
            ordered.append(remaining.pop(match))
        def available(item,kind):
            src=item.get(kind+"_source") or {}
            return bool(item.get(kind) or (src.get("path") and Path(src["path"]).is_file()))
        if len(ordered)!=len(points) or not ordered or not all(available(item,k) for item in ordered for k in ("uv","pl")):
            bundle={**bundle,"links":[]}
        else:
            bundle={**bundle,"links":ordered}
        payload[key]=bundle
    return payload

def _notebook_document(payload,result,name):
    reference=payload.get("reference_name") or payload.get("reference_bundle",{}).get("name") or "Referencia"
    sample=payload.get("sample_name") or payload.get("sample_bundle",{}).get("name") or "Analito"
    ref_bundle=payload.get("reference_bundle",{}) or {}; sample_bundle=payload.get("sample_bundle",{}) or {}
    phi=float(payload.get("phi_reference",0))/100; nr=float(payload.get("n_reference",1)); nx=float(payload.get("n_sample",1))
    origin="True" if payload.get("origin") else "False"; i=1; cells=[]
    instruments=payload.get("export_equipment") or {}
    intro_lines=_notebook_intro_note(payload,reference,sample,ref_bundle,sample_bundle).split("\n",1)
    cells.append(_notebook_text_cell(intro_lines[0],"Title"))
    if len(intro_lines)>1:
        cells.append(_notebook_text_cell(intro_lines[1],"Text"))
    cells.append(_notebook_text_cell("Equipos confirmados: UV-Vis "+str(instruments.get("uvvis","no especificado"))+"; PL "+str(instruments.get("pl","no especificado"))+".","Text"))
    cells.append(_notebook_code_cell('ClearAll["Global`*"];',i)); i+=1
    format_cells=[_notebook_text_cell("Formato para Plot UV-Vis"),
        _notebook_code_cell('uvSingleFormat = {Frame -> True, FrameStyle -> Directive[Thick, Black, 10], FrameLabel -> {"Longitud de onda (nm)", "Abs (U. A.)"}, LabelStyle -> Directive[Bold], ImageSize -> Medium};',i)]; i+=1
    format_cells.extend([_notebook_text_cell("Formato para Plot PL"),
        _notebook_code_cell('plFormat = {Frame -> True, FrameStyle -> Directive[Thick, Black, 10], FrameLabel -> {"Longitud de onda (nm)", "Intensidad (U. A.)"}, LabelStyle -> Directive[Bold], ImageSize -> Medium};',i)]); i+=1
    format_cells.extend([_notebook_text_cell("Formato para Plot PLQY"),
        _notebook_code_cell('plqyFormat = {Frame -> True, FrameStyle -> Directive[Black, Thick, 12], FrameLabel -> {"Abs. de excitación", "Intensidad PL"}, LabelStyle -> Directive[Bold], PlotRange -> All};',i)]); i+=1
    cells.append(_notebook_subsection("Formatos",format_cells,"Subtitle"))
    function_cells=[_notebook_text_cell("Funciones de extracción y tratamiento de datos")]
    for code in [
        'ToNumeric[value_] := Quiet[Check[N@ToExpression[StringReplace[ToString[value], {"E" -> "*^", "e" -> "*^"}]], $Failed]];',
        'DataSelectCol[data_, col1_, col2_] := Module[{pairs}, pairs = Cases[data, row_List /; Length[row] >= Max[col1, col2] :> {ToNumeric[row[[col1]]], ToNumeric[row[[col2]]]}]; SortBy[Select[pairs, MatchQ[#, {_?NumericQ, _?NumericQ}] &], First]];',
        'DataArrange[data_] := Module[{rows, pairs}, rows = If[ListQ[data], data, {}]; rows = Map[Which[StringQ[#], StringSplit[StringTrim[#]], ListQ[#] && Length[#] == 1 && StringQ[First[#]], StringSplit[StringTrim[First[#]]], True, #] &, rows]; pairs = Cases[rows, row_List :> If[Length[row] >= 2, {ToNumeric[row[[1]]], ToNumeric[row[[2]]]}, Nothing], {1}]; SortBy[Select[pairs, MatchQ[#, {_?NumericQ, _?NumericQ}] &], First]];',
        'AbsAt[data_, lambda_, blank_: {}] := Interpolation[data, InterpolationOrder -> 1][lambda] - If[blank === {}, 0, Interpolation[blank, InterpolationOrder -> 1][lambda]];',
        'SumRange[data_, range1_, range2_, blank_: {}] := NIntegrate[Interpolation[data, InterpolationOrder -> 1][x] - If[blank === {}, 0, Interpolation[blank, InterpolationOrder -> 1][x]], {x, range1, range2}];',
        'PLQYcalc[mx_, mr_] := phiReference (mx/mr) (nSample/nReference)^2;',
        'R2PL[data_, m_, b_] := Module[{y, yp, st}, y = data[[All, 2]]; yp = (m*#[[1]] + b &) /@ data; st = Total[(y - Mean[y])^2]; If[st == 0, 1, 1 - Total[(y - yp)^2]/st]];'
    ]:
        function_cells.append(_notebook_code_cell(code,i)); i+=1
    cells.append(_notebook_subsection("Funciones",function_cells,"Subtitle"))
    variable_cells=[_notebook_text_cell("Parámetros del análisis")]
    for code in [
        'nombreProyecto = '+_wl_quote(name)+';', 'nombreReferencia = '+_wl_quote(reference)+';', 'nombreAnalito = '+_wl_quote(sample)+';',
        'lambdaEx = '+_wl_num(payload.get("lambda_ex",400))+'; lambda0 = '+_wl_num(payload.get("lambda0",500))+'; lambdaF = '+_wl_num(payload.get("lambdaf",700))+';',
        'phiReference = '+_wl_num(phi)+'; nSample = '+_wl_num(nx)+'; nReference = '+_wl_num(nr)+'; ajusteAlOrigen = '+origin+';'
    ]:
        variable_cells.append(_notebook_code_cell(code,i)); i+=1
    cells.append(_notebook_subsection("Variables PLQY",variable_cells,"Subtitle"))
    import_cache={}
    ref_group,i,ref_vars,ref_uv_series,ref_pl_series,ref_uv_blank,ref_pl_blank=_notebook_measurement_group("Referencia",reference,ref_bundle,result["reference_points"],i,import_cache,instruments); cells.append(ref_group)
    sample_group,i,sample_vars,sample_uv_series,sample_pl_series,sample_uv_blank,sample_pl_blank=_notebook_measurement_group("Analito",sample,sample_bundle,result["sample_points"],i,import_cache,instruments); cells.append(sample_group)
    def points_expression(descriptors,saved,uv_series,pl_series,uv_blank,pl_blank):
        if not descriptors: return _wl_points(saved)
        return (f"Table[{{AbsAt[{uv_series}[[k]], lambdaEx, {uv_blank}], "
                f"SumRange[{pl_series}[[k]], lambda0, lambdaF, {pl_blank}]}}, "
                f"{{k, 1, Min[Length[{uv_series}], Length[{pl_series}]]}}]")
    ref_data=points_expression(ref_vars,result["reference_points"],ref_uv_series,ref_pl_series,ref_uv_blank,ref_pl_blank)
    sample_data=points_expression(sample_vars,result["sample_points"],sample_uv_series,sample_pl_series,sample_uv_blank,sample_pl_blank)
    calc_cells=[_notebook_text_cell("Extracción por tratamiento de datos; ajuste lineal y cálculo relativo de PLQY.")]
    reference_fit_code='ajusteReferencia = If[ajusteAlOrigen, FindFit[PuntosRef, m*x, {m}, x], FindFit[PuntosRef, m*x + b, {m, b}, x]];'
    if payload.get("reference_fit_override"):
        fit=result["reference_fit"]
        reference_fit_code='ajusteReferencia = {m -> '+_wl_num(fit["slope"])+', b -> '+_wl_num(fit["intercept"])+'};'
    for code in [
        'PuntosRef = '+ref_data+';', 'PuntosAnalito = '+sample_data+';',
        reference_fit_code,
        'ajusteAnalito = If[ajusteAlOrigen, FindFit[PuntosAnalito, m*x, {m}, x], FindFit[PuntosAnalito, m*x + b, {m, b}, x]];',
        'pendienteReferencia = m /. ajusteReferencia; interceptoReferencia = If[ajusteAlOrigen, 0, b /. ajusteReferencia];',
        'pendienteAnalito = m /. ajusteAnalito; interceptoAnalito = If[ajusteAlOrigen, 0, b /. ajusteAnalito];',
        'ecReferencia = pendienteReferencia*x + interceptoReferencia; ecAnalito = pendienteAnalito*x + interceptoAnalito;',
        'r2Referencia = R2PL[PuntosRef, pendienteReferencia, interceptoReferencia]; r2Analito = R2PL[PuntosAnalito, pendienteAnalito, interceptoAnalito];',
        'plqyPorcentaje = 100*PLQYcalc[pendienteAnalito, pendienteReferencia];',
        'xMinPLQY = Min[Join[PuntosRef[[All, 1]], PuntosAnalito[[All, 1]]]]; xMaxPLQY = Max[Join[PuntosRef[[All, 1]], PuntosAnalito[[All, 1]]]];',
        'yMaxPLQY = Max[Join[PuntosRef[[All, 2]], PuntosAnalito[[All, 2]]]]; rangoGraficaPLQY = {{Min[0, xMinPLQY], 1.05*xMaxPLQY}, {Min[0, Min[Join[PuntosRef[[All, 2]], PuntosAnalito[[All, 2]]]]], 1.05*yMaxPLQY}};'
    ]:
        calc_cells.append(_notebook_code_cell(code,i)); i+=1
    calc_cells.append(_notebook_text_cell(f"PLQY registrado: {float(result['result_percent']):.7g} %; R² referencia: {float(result['reference_fit']['r2']):.6g}; R² analito: {float(result['sample_fit']['r2']):.6g}."))
    calc_cells.append(_notebook_code_cell('{plqyPorcentaje, pendienteReferencia, interceptoReferencia, r2Referencia, pendienteAnalito, interceptoAnalito, r2Analito}',i)); i+=1
    cells.append(_notebook_subsection("Cálculo PLQY",calc_cells,"Subtitle"))
    graph_code='graficoPLQY = Show[{ListPlot[{PuntosAnalito, PuntosRef}, Frame -> True, FrameStyle -> Directive[Black, Thick, 12], FrameLabel -> {"Abs. a " <> ToString[lambdaEx] <> " nm", "\\!\\(\\*SubscriptBox[\\(Intensidad\\), \\(PL\\)]\\)"}, LabelStyle -> Directive[Bold], PlotRange -> rangoGraficaPLQY], Plot[{ecAnalito, ecReferencia}, {x, xMinPLQY, xMaxPLQY}]}]'
    graph_input=_notebook_code_cell(graph_code,i)
    graph_output='Cell[CellGroupData[{'+graph_input+',Cell[BoxData['+_notebook_output(result,payload)+'],"Output",CellLabel->'+_wl_quote(f"Out[{i}]=")+',ExpressionUUID->'+_wl_quote(str(uuid.uuid4()))+']},Open]]'
    cells.append(_notebook_subsection("Gráfica PLQY",[
        _notebook_text_cell("Show de los puntos experimentales y la regresión lineal; edita ListPlot, PlotRange o los ajustes para personalizar la figura."),graph_output],"Subtitle"))
    header=('(* Content-type: application/vnd.wolfram.mathematica *)\n\n(*** Wolfram Notebook File ***)\n(* CreatedBy=\'Wolfram 15.0\' *)\n\n(* Beginning of Notebook Content *)\n')
    return header+'Notebook[{\n'+",\n".join(cells)+'\n},WindowTitle->'+_wl_quote(name+' · PLQY relativo')+',StyleDefinitions->"Default.nb",CellLabelAutoDelete->False]'

class PLQYNotebookAgent:
    """Prepara el cuaderno reproducible de PLQY a partir del análisis guardado."""
    @staticmethod
    def create(payload,result,name):
        return _notebook_document(prepare_notebook_payload(payload,result),result,name)

def referenceConditionText(payload,role):
    bundle=payload.get(role+"_bundle",{}) or {}
    return bundle.get("metadata") or "Condiciones completas asociadas en la medición original."

if __name__=="__main__":
    api=API()
    # Ajustar el tamaño inicial al área utilizable del monitor. En pantallas
    # pequeñas, el panel de acciones podrá desplazarse sin quedar fuera de pantalla.
    try:
        from gi.repository import Gtk, Gdk
        Gtk.init_check(None)
        display=Gdk.Display.get_default()
        monitor=display.get_primary_monitor() if display else None
        workarea=monitor.get_workarea() if monitor else None
        if workarea:
            width=max(900,min(1400,int(workarea.width*0.94)))
            height=max(600,min(920,int(workarea.height*0.90)))
        else:
            width,height=1180,700
    except Exception:
        width,height=1180,700
    min_width=min(900,width)
    min_height=min(560,height)
    webview.create_window("PLQY Studio · análisis de fotoluminiscencia",(APP_DIR/"web"/"index.html").as_uri(),js_api=api,width=width,height=height,min_size=(min_width,min_height),background_color="#f5f7fb")
    webview.start()
