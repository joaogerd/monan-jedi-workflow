# Scientific figures from MPAS-JEDI feedback

The `experiment status` command verifies orchestration, and `diagnose`
investigates failures. **Neither demonstrates scientific quality.**
The optional `experiment plots` command reads the **actual JEDI observation
feedback** saved in the experiment and produces paired O–B/O–A figures, plus campaign continuity and variational
cost convergence when the required manifests, logs and workflow state exist.

## Usage (no jobs, read-only scientific products)

```bash
cd /p/projetos/monan_das/joao.gerd/work/teste-7dias
python -m pip install -e '/p/projetos/monan_das/joao.gerd/projects/monan-jedi-workflow[plots]'
experiment plots .
```

The plotting dependency is optional. It is installed into the **login-node**
Python environment; no Conda/Python installation is needed on PBS compute
nodes, and no scientific job is resubmitted.

To limit variables or choose an output directory:

```bash
experiment plots . --variables airTemperature,stationPressure,atmosphericRefractivity
experiment plots . --output diagnostics/figures
```

Output directory (default: `diagnostics/figures/`):

- `<observer>_<variable>.png`: a three-panel diagnostic (RMSE, bias, and
  number of paired accepted observations per cycle)
- `paired_feedback.csv`: tabular values for all available combinations
- `campaign_completion.png`: timeline, only if **every** expected cycle has
  valid JEDI/MPAS stage manifests and SQLite records all tasks successful
- `jedi_cost_convergence.png`: normalized quadratic cost J/J₀ from JEDI logs,
  blue individual trajectories, teal median and cross-cycle interquartile band;
  incomplete coverage is explicitly reported
- `jedi_cost_convergence_comparison.png`: median and interquartile range of
  normalized cost over validated cycles, on one plot when at least two outer
  loops have data. Each loop uses its own initial cost.
- `jedi_cost_reduction_by_cycle.png`: relative cost reduction for each
  validated cycle with data for all outer loops, computed from the initial
  cost of the first loop and the final cost of the last. The dashed line
  indicates the arithmetic mean across the plotted cycles.
- `observation_fit_summary.png`: percent reduction from mean per-cycle O−B RMSE
  to mean per-cycle O−A RMSE, grouped by observer, variable and unit. Each bar
  reports the number of validated cycles with paired values. Groups with
  zero background RMSE are omitted because the percentage is undefined.
- `jedi_cost_components_<cycle>.png`: optional detailed plot of J, Jb and JoJc
  for the first cycle with both logged components; residual norm is shown
  only if uniquely identified by iteration in the log
- `campaign_completion.csv`, `jedi_convergence.csv`, `jedi_cost_iterations.csv`,
  `jedi_cost_components.csv`:
  traced operational and minimizer evidence, including JEDI log SHA-256
- `manifest.json`: expected campaign cycles, absent feedback files,
  skipped variables (with reasons), and generated figure names

## Scientific interpretation

Observations are paired at the *same locations* for O–B and O–A. Selection is
the intersection of the selected endpoint EffectiveQC groups equal to zero, finite and
unmasked values. Observations and both HofX fields must have matching shapes. The physical
unit is taken from `ObsValue`: the background and final HofX groups may omit their `units`
attribute (as in operational JEDI output), but an explicitly conflicting unit
is rejected. If `ObsValue` has no unit, the variable is skipped and explained
in the manifest. This is a metadata convention, not a numerical unit conversion.
The figures do **not** calculate forecast scores or establish independent
validation: they are fit-to-assimilated-observations diagnostics.

The command reads feedback files from

```text
work/jedi/<YYYYMMDDTHHMMSSZ>/Data/os/
  obsout_3dvar_sondes.nc4
  obsout_3dvar_sfc.nc4
  obsout_3dvar_gnssroref.nc4
```

If a file is missing or lacks `ObsValue`, `hofx0`, the selected final HofX or compatible
`EffectiveQC`, no values are fabricated. The manifest records the gap and
the command exits nonzero if no figure can be generated.

A successful `experiment status` or PBS `Exit_status=0` does not imply
these diagnostics exist or that a model forecast is scientifically accurate.
For maps, vertical diagnostics, independent verification, and other
observation formats, new data readers/validation contracts must be added.

## Historical M3 methodology and compatibility

The convergence and continuity readers adapt the historical script
[`scripts/generate_campaign_figures.py`](https://github.com/joaogerd/monan-jedi-workflow/blob/feature/2025-reference-case/scripts/generate_campaign_figures.py)
to the **current** `campaign.yaml`, `.simpleworkflow/state.sqlite3`, JEDI
`jedi-validation.json`, MPAS `mpas-validation.json` and real `jedi.stdout.log`
contracts. No historical campaign results are copied or mixed into the new
experiment.

The total quadratic cost `Quadratic cost function: J (iter)` is extracted
without conflating it with `Jb` or `JoJc`. If iteration zero is missing, the
initial nonlinear `CostFunction: Nonlinear J` is used as in historical M3.
When the inner counter restarts at a nonlinear-cost boundary, the diagnostic reports costs separately by outer loop. The cost CSVs include an `outer_loop` column and multi-outer figures carry suffixes `_outer01`, `_outer02`, and so on. Each curve is normalized by its own initial cost. Ambiguous restarts are reported as gaps.
Only real cost curves contribute to the figure. For incomplete manifests,
missing logs or non-success SQLite states, the report retains the specific
failure rather than depicting all-green continuity.

The manifest's `operational_and_variational` section reports coverage,
monotonicity and the mean cost reduction. **Cost convergence does not imply
forecast quality.** Check all gaps before interpreting the campaign as
scientifically validated.

## Padrão visual institucional M3

Todas as figuras são renderizadas com a identidade visual descrita em
[padrao_figuras.md](https://github.com/GAD-DIMNT-CPTEC/monan-jedi-2026/blob/main/docs/relatorios/padrao_figuras.md):
fundo branco, DejaVu Sans, títulos alinhados à esquerda, metadados da campanha
em subtítulos cinza, datas UTC com dia/mês e horário Z, eixos discretos e
arquivos **PNG (200 dpi), PDF e SVG**. O RMSE usa azul para O–B e verde-água
para O–A, médias tracejadas e preenchimento meramente visual entre as curvas.
A convergência usa curvas individuais azul discreto, mediana verde-água e
faixa interquartil (25–75%) calculada entre os ciclos — não é intervalo de
confiança. A decomposição detalhada usa J azul, Jb laranja e JoJc verde-água,
no mesmo layout branco. Componentes ausentes nunca são inferidos pela diferença. O estilo não modifica os CSVs
nem os filtros científicos.

## Tempos de execução

Execute `experiment timing .` no diretório do experimento depois da execução.
O comando abre o histórico SQLite do simpleWorkflow em modo somente leitura
e grava em `diagnostics/timing/`:

- `summary.json`: tempo entre o início da primeira execução finalizada e
  o término da última, soma dos tempos das execuções registradas e contagem
  dos registros com duração.
- `task_timing.csv`: uma linha por tentativa, com início, fim, estado e
  tempo decorrido em segundos. Tentativas sem horário inicial ou final
  ficam sem duração.
- `stage_timing.csv`: soma das tentativas por fase, etapa e ação. As linhas
  com ação `all` já incluem as ações individuais.

O tempo decorrido das tarefas inclui a espera do subprocesso, inclusive
eventual fila PBS e polling nas tarefas de execução. As somas por etapa
podem incluir tentativas repetidas ou sobrepostas. O tempo total inclui
intervalos entre retomadas de execuções finalizadas. As figuras são geradas
em uma chamada posterior e ficam fora desse histórico. Para medir essa
chamada no shell Bash, use `time experiment plots .`.

## Mapas espaciais de incremento

Para comparar uma campanha de 60 km com a rodada de referência de 240 km,
use o mesmo `experiment plots` do diagnóstico:

```bash
experiment plots "$CASO_60" --spatial-reference-240 "$CASO_240" \
  --mesh-240 "$MALHA_240" --mesh-60 "$MALHA_60"
```

Por padrão, são gerados mapas do primeiro ciclo em 850 e 500 hPa.
Use `--spatial-cycle 20260130T000000Z` e `--spatial-levels 850 500` para
escolher o ciclo e os níveis. As malhas externas são necessárias quando o
estado não contém as coordenadas de célula. O diagnóstico grava PNG, PDF,
SVG e CSV de estatísticas em `diagnostics/figures/spatial/` e registra os
produtos no manifesto. As linhas de costa Natural Earth são incluídas com o
pacote. Cartopy é opcional para a projeção Robinson.

### Comparação entre experimentos na mesma malha

Passe a rodada de referência em `--spatial-reference` e o NetCDF da malha
compartilhada em `--spatial-mesh`. Os rótulos seguem a ordem referência e
experimento.

```bash
experiment plots "$CASO_2_OUTER" \
  --spatial-reference "$CASO_1_OUTER" --spatial-mesh "$MALHA_60" \
  --spatial-labels "1 outer · 10 inner" "2 outer · 50/100 inner" \
  --spatial-cycle 20260206T000000Z --spatial-levels 850 500
```

Use `--cost-cycle YYYYMMDDTHHMMSSZ` para escolher o ciclo dos gráficos
detalhados de decomposição e resíduo. A convergência agregada continua usando
todos os ciclos, e `--spatial-cycle` seleciona os mapas independentemente.

### Monitoramento da assimilação

```bash
experiment plots . --monitoring --monitoring-cycle 20260206T000000Z
```

A opção `--monitoring` analisa o feedback IODA e os logs existentes. Os
produtos ficam em `diagnostics/figures/monitoring/` ou no subdiretório
`monitoring/` de `--output`. Com `--monitoring-cycle`, o diagnóstico também
gera histogramas e mapas dos desvios disponíveis para o ciclo selecionado.

- `qc_counts.csv` conta valores observados válidos no feedback por grupo
  EffectiveQC e código, incluindo flags ausentes. As figuras mostram o
  denominador, QC = 0 e a fração aceita por grupo. Os códigos são preservados
  como gravados no IODA.
- `vertical_profiles.csv` registra contagens, somas e somas de quadrados dos
  pares válidos por camada. Os perfis agregam viés e RMSE por observação.
  Para radiossondas, usa pressão com unidade explícita. Para GNSS-RO, usa a
  altura de impacto, ou altura quando esta é a coordenada disponível, com
  a coordenada identificada no produto. Recortes global e América do Sul
  (90°W–30°W, 60°S–15°N).
- `minimizer_summary.csv` registra as iterações e o primeiro e último
  resíduo efetivamente disponíveis por ciclo e outer. A normalização usa
  o primeiro resíduo registrado, cuja iteração está no CSV. Essa série
  descreve o resíduo disponível no log. A identificação do critério de
  parada exige a métrica testada pela versão instalada do minimizador.

As figuras `latitude_column_*.png` mostram latitude × tempo, incluindo ciclos
sem dados. As figuras `latitude_pressure_*.png`, `latitude_impactHeightRO_*.png`
ou `latitude_height_*.png` agregam os pares no período por camada e latitude.
Cada figura contém RMSE O−B, RMSE O−A, a diferença O−A menos O−B entre os
RMSEs e o número de pares. Células sem pares ficam em branco.
`latitude_statistics.csv` preserva contagem, somas e somas dos quadrados por
ciclo e faixa de 10°, permitindo agregar outras janelas sem reler o IODA.
As linhas de coluna e as linhas por camada representam agregações distintas.

Use `--final-outer 2` to require `hofx2` as the final evaluation. By default
the highest numeric HofX index is selected per file. The manifest records
the analysis and QC groups used for each successful variable and cycle.

Para reproduzir um diagnóstico parcial, use `--through-cycle YYYYMMDDTHHMMSSZ`.
O corte é inclusivo e deve corresponder a um ciclo do calendário. Os resumos
usam os ciclos validados no recorte. O último ciclo de um recorte intermediário
continua exigindo validação MPAS.

Com `--monitoring`, os mapas em `monitoring/synoptic/` agregam os pares
O−B e O−A dos ciclos validados por hora UTC e célula de 5° × 5°. Para
radiossondas e GNSS-RO, cada figura corresponde a uma camada da coordenada
vertical registrada. Cada par tem o mesmo peso. A variância populacional
é calculada dentro de cada célula e aparece apenas com pelo menos dois
pares. As escalas de cor são comuns a O−B e O−A em cada linha da figura.

Use `--analysis-increments` para gerar os mapas A−B de temperatura e vento
na malha nativa do próprio experimento, sem rodada de referência.
`--spatial-cycle` escolhe o mapa individual (padrão: último ciclo validado)
e `--spatial-levels` seleciona níveis em hPa (padrão: 850 e 500).
A variância populacional de A−B é calculada por célula e hora UTC sobre
os ciclos validados do recorte, com pelo menos dois valores por célula.
Os arquivos ficam em `analysis_increments/`, com cobertura no manifesto.
