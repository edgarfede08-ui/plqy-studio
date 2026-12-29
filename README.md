# PLQY Studio

Public source snapshot and installation notes: [PUBLICATION.md](PUBLICATION.md).

Interfaz de escritorio independiente para organizar archivos de experimentos PLQY y calcular el método relativo. Se ejecuta separada del Organizador de Experimentos; los datos originales no se modifican.

## Inicio

Desde Linux Mint, abre una terminal en esta carpeta y ejecuta:

```bash
./launch.sh
```

El lanzador utiliza el entorno Python existente en `../Organizador/.venv`. La interfaz requiere pywebview y sus componentes gráficos GTK/WebKit.

## Inicio y cuadernos

Al abrir, las pestañas **Análisis**, **Referencias** y **Proyectos** muestran el catálogo. En cada pestaña puedes buscar, filtrar favoritos y seleccionar registros para editarlos, eliminarlos o marcarlos como favoritos. Los proyectos aparecen como carpetas cuadradas con sus notas, muestras y mediciones. **Sin carpeta** reúne mediciones guardadas sin proyecto contenedor. Los botones de selección no modifican los registros hasta ejecutar una acción. Usa **Nueva medición** para elegir una referencia guardada o una carpeta. **Inicio** permite regresar al historial y **Continuar sesión** recupera el trabajo abierto en memoria. El botón **.nb** abre el cuaderno histórico asociado cuando existe.

Los cuadernos históricos están en `Notebooks_Wolfram/`. El archivo `indice.json` relaciona cada cuaderno con su registro y señala si utiliza espectros o puntos procesados. La migración conserva intactos los JSON y espectros originales. Las referencias y comparaciones independientes se exportan a partir de sus puntos registrados.

Para actualizar los cuadernos después de modificar registros, ejecuta desde esta carpeta

```bash
../Organizador/.venv/bin/python migrate_notebooks.py
```

Usa `--force` para regenerarlos todos. El formato incluye secciones de formatos, funciones, variables, referencia, analito, cálculo y gráfica. Los cuadernos con espectros disponibles importan los archivos originales o conservan los espectros registrados cuando no se encuentra su origen.

## Flujo propuesto

1. Usa el botón circular de carpeta, en la barra superior, para elegir el conjunto de referencia. El nombre de la carpeta se toma como nombre de proyecto; el nickname es opcional.
2. Revisa la tabla de archivos. Asigna técnica y equipo en cada fila; puedes seleccionar varios archivos con Ctrl/⌘ o Alt y luego usar **Asignar equipo**.
3. Si un archivo ancho contiene varias mediciones, selecciónalo y abre **Selección de datos**. Marca las curvas que deben participar; el formato Cary 5000 del CSV de Rodamina usa pares X/Y repetidos y el primer par corresponde al blanco EtOH. Para otros archivos, también existe la estructura de una columna X común y varias Y.
4. Antes de abrir **Vincular UV‑Vis + PL**, marca con checkbox los archivos UV‑Vis y PL que quieras usar. Los selectores mostrarán únicamente curvas de esos archivos; cada columna Cary queda identificada por su índice.
5. Marca con checkbox los archivos que contienen los blancos y abre **Seleccionar blancos**. El blanco UV‑Vis puede ser el primer par del CSV de Cary (p. ej., EtOH), aunque el archivo siga clasificado como UV‑Vis normal; selecciónalo por archivo y columnas. Los blancos elegidos se restan antes de la interpolación/integración.
6. Pulsa **Usar conjunto como referencia**; guarda la referencia con la nota que la identifica.
7. Pulsa **Abrir carpeta de analito**, asigna sus técnicas/equipos, selecciona las columnas, vincula cada par y configura sus blancos.
8. Define λex, la ventana de integración PL λ₀–λf, PLQY de referencia, índices de refracción y el tipo de ajuste. El mismo λex y la misma ventana se aplican a referencia y analito.
9. Pulsa **Calcular PLQY**. La tarjeta incluye el porcentaje, pendientes, ordenadas al origen y R². El gráfico muestra absorbancia frente a área PL integrada, con marco; la referencia usa línea continua y el analito línea punteada.
10. Para conservar la sesión completa, abre el cassette y pulsa **Guardar medición completa**. El proyecto guarda curvas, referencia usada, archivos, vínculos, parámetros, regresiones y resultado; se puede reabrir desde **Lista → Proyectos**. Los resultados anteriores de la lista también se pueden convertir a proyectos.
11. Usa **Exportar CSV** para los puntos y parámetros, o **Abrir .nb** para generar y abrir un notebook de Mathematica con los puntos, regresiones y el gráfico `Show`/`ListPlot` editable.

## Equipos y formatos

El botón del microscopio abre los perfiles de formato. Se incluyen perfiles para exportación UV‑Vis en CSV con pares de columnas, Cary 5000 con pares X/Y por medición (el primer par puede ser el blanco), archivos SSM de STELLAR NET y tablas genéricas. Al añadir un equipo, elige si el archivo contiene una curva X/Y, pares X/Y repetidos o una columna X común con varias Y; esta última estructura crea una curva seleccionable por cada columna de absorbancia. También puedes configurar extensión, número de encabezados, separador y unidades. También se puede elegir un archivo ejemplo para revisar cuántas columnas y filas numéricas detecta.

El selector de técnica admite UV‑Vis, PL, Blanco UV‑Vis, Blanco PL y Otro. Los archivos SSM/SMM se proponen como PL y los nombres con tokens UV/UV‑Vis como absorbancia; confirma o corrige la clasificación en la tabla.

## Referencias y análisis guardados

El botón de cassette ofrece dos acciones independientes: **Guardar referencia** conserva un conjunto reutilizable, y **Guardar medición completa** conserva la sesión del PLQY. Las sesiones se editan desde **Lista → Proyectos** y se pueden reabrir para recuperar las curvas, las condiciones, el ajuste y la gráfica. El botón de lista filtra referencias, analitos, proyectos y análisis anteriores; seleccionar un análisis recupera su gráfica y condiciones en el panel lateral.

Los archivos de salida se guardan en `Resultados_PLQY` dentro de la carpeta de trabajo. Los perfiles de equipos, referencias, proyectos y análisis anteriores se guardan en la carpeta `data` de esta aplicación.
