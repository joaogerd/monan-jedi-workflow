# Primeiro experimento MONAN–JEDI na JACI

Este tutorial acompanha o pacote do checkout em que está publicado. A receita distribuída usa MPAS-JEDI com 3DVar/FGAT e o simpleWorkflow como controlador no nó de login. WPS, MPAS, JEDI e Obs2IODA usam a instalação científica da JACI. As etapas que exigem computação são submetidas via PBS nativo.

## 1. Instalar em um terminal novo

Abra um novo terminal Bash no nó de login. Se `conda` ainda não estiver disponível, carregue a inicialização do Conda da sua instalação. Use um nome de ambiente inédito e uma pasta nova para o checkout.

```bash
conda create -n monan-jedi-release python=3.11 pip
conda activate monan-jedi-release
unset PYTHONPATH PYTHONHOME

git clone https://github.com/joaogerd/monan-jedi-workflow.git
cd monan-jedi-workflow
# Para testar um commit ou tag específico, selecione-o aqui com git switch --detach.
git switch --detach HEAD
git rev-parse HEAD
python -m pip install '.[plots]'

cd /tmp
python -m pip check
python -m pip show monan-jedi-workflow simpleworkflow
command -v experiment swf diagnose
experiment create --help
swf run --help
python -c 'import monan_jedi_workflow; print(monan_jedi_workflow.__file__)'
```

Clone a branch definida como padrão no GitHub, ou selecione explicitamente o mesmo commit ou tag do tutorial que está seguindo. Guarde o SHA mostrado por `git rev-parse HEAD`. O import de teste deve apontar para o ambiente Conda em `site-packages`. O simpleWorkflow vem como dependência Git fixada pelo pacote. O extra `plots` instala Matplotlib para o pós-processamento. A instalação requer acesso ao GitHub e ao índice Python configurado.

O Conda controla o workflow no login. Use a instalação científica já provisionada para os jobs PBS. Evite carregar manualmente o Spack ou sobrepor `PATH`, `LD_LIBRARY_PATH` e MPI com módulos de outra instalação.

## 2. Preparar um workspace isolado

Use o caminho autorizado do seu projeto. Se a sua conta estiver em outro grupo ou o nome do diretório pessoal diferir de `$USER`, ajuste `JACI_PROJECT`. Escolha um sufixo novo ao repetir a aceitação.

```bash
JACI_PROJECT="/p/projetos/monan_das/$USER"
WORKSPACE="$JACI_PROJECT/onboarding-release"
CASE="$WORKSPACE/experiments/primeiro-experimento"
unset STACK_ROOT MONAN_JEDI_INSTALL_ROOT MONAN_MESH_ROOT MONAN_PHYSICS_ROOT
unset MONAN_BMATRIX_ROOT MONAN_INPUT_ROOT MONAN_GFS_ROOT MONAN_LIBFABRIC_ROOT
unset MONAN_JACI_LOADER

test -d "$JACI_PROJECT" && test -w "$JACI_PROJECT" &&
  mkdir -p "$WORKSPACE/experiments"
printf '%s\n' "$WORKSPACE" "$CASE"
```

`WORKSPACE` e `CASE` são conveniências do shell. `--workspace` exige um diretório existente dentro da árvore do projeto JACI inferida do destino. Para testar a configuração do zero, confirme que `$WORKSPACE/site.yaml` e `$CASE` ainda não existem. O workspace é gravável e os recursos científicos podem ser compartilhados.

### Recursos que o perfil precisa resolver

| Variável | O que deve apontar |
|---|---|
| `STACK_ROOT` | Raiz da instalação Spack-stack correspondente ao manifesto do runtime |
| `MONAN_JEDI_INSTALL_ROOT` | Prefixo instalado, com `bin/` e `share/monan-jedi/install-manifest.json` do contrato v2 |
| `MONAN_MESH_ROOT` | Diretório da malha e das partições da geometria de referência |
| `MONAN_PHYSICS_ROOT` | Diretório das tabelas de física do MPAS |
| `MONAN_BMATRIX_ROOT` | Diretório dos arquivos de covariância da malha e dos níveis verticais da receita |
| `MONAN_INPUT_ROOT` | Diretório pai de `observations/`, com PREPBUFR e GNSS-RO organizados conforme `science/obs2ioda.yaml` |
| `MONAN_GFS_ROOT` | Diretório pai das pastas `YYYYMMDDHH/` com o GRIB2 de inicialização |
| `MONAN_LIBFABRIC_ROOT` | Diretório das bibliotecas libfabric compatíveis com a instalação científica |

Use caminhos absolutos existentes e legíveis pelos nós de computação. O manifesto define o setup científico e os módulos usados no PBS. O perfil guarda os caminhos, e o `environment.sh` gerado para o caso os exporta. Para outra geometria, as raízes específicas da receita podem prevalecer sobre as de referência. `MONAN_JACI_LOADER` é opcional na rota legada.

## 3. Criar o primeiro caso

Exemplo de duas análises a 240 km. Para usar a data abaixo, tenha GFS de **29/01/2026 18 UTC** e observações de **30/01/2026 00 e 06 UTC**. Caso contrário, escolha um início coberto pelos seus dados.

```bash
experiment create "$CASE" --workspace "$WORKSPACE" \
  --recipe mpas-jedi-3dvar --resolution 240km --mode cold \
  --start 2026-01-30T00:00:00Z --duration PT6H

cd "$CASE" && source ./environment.sh
```

Na primeira criação, o comando procura as instalações e os dados no projeto. Em um terminal interativo pede a escolha quando houver múltiplos stacks válidos e solicita caminhos existentes para os recursos necessários que não encontrar. A configuração bem-sucedida grava `$WORKSPACE/site.yaml`, isolado do perfil principal da conta. Para usar um perfil verificado já existente, informe `--site /caminho/site.yaml` na criação. O subcomando `experiment site init` grava no **projeto principal**, mesmo se executado de uma subpasta. Para o teste isolado, deixe `experiment create --workspace` gerar o perfil. Consulte a [regra de seleção do perfil](persistent-site-environment.md).

Se o carregamento de `environment.sh` falhar, corrija os caminhos na origem do perfil e crie outro caso de teste. Depois de carregar, confira `$WORKSPACE/site.yaml`, `science/site.yaml` e as exportações:

```bash
printenv STACK_ROOT MONAN_JEDI_INSTALL_ROOT MONAN_MESH_ROOT MONAN_PHYSICS_ROOT \
  MONAN_BMATRIX_ROOT MONAN_INPUT_ROOT MONAN_GFS_ROOT MONAN_LIBFABRIC_ROOT
```

O caso contém `campaign.yaml` (calendário e etapas), `science/` (configuração científica efetiva) e os arquivos que conectam WPS, MPAS e JEDI. `work/` recebe os produtos científicos, e `.simpleworkflow/` guarda o estado de execução. Para configurar uma máquina explicitamente via `--machine`, siga o [guia de novo site](installation/configuring-new-site.md).

## 4. Conferir entradas e gerar o plano

No diretório do caso, com `environment.sh` carregado, execute em ordem e pare se algum comando falhar:

```bash
experiment check campaign.yaml
experiment export campaign.yaml
experiment validate workflow.yaml
experiment plan workflow.yaml
experiment check-inputs .
```

`check-inputs` verifica o GFS inicial e as observações de todos os ciclos da campanha. Para o exemplo, o GFS esperado é `$MONAN_GFS_ROOT/2026012918/gfs.t18z.pgrb2.0p25.f000`. Resolva cada `[MISSING]` antes do teste de aceitação. A aquisição HTTPS, quando configurada, pertence ao WPS e requer uma URL válida e um cache gravável.

Confira também executáveis, módulos, partições MPAS, física, matriz B, permissões, fila e limites PBS. Os YAMLs de `science/` mostram os recursos efetivos de cada etapa. O plano curto tem **9 tarefas de inicialização e 15 de ciclagem**. As tarefas marcadas `local` coordenam a execução no login e podem submeter jobs PBS quando executadas.

## 5. Executar e verificar

A partir do mesmo terminal e diretório, após aprovar o plano e os insumos:

```bash
set -o pipefail
experiment run workflow.yaml --ui plain 2>&1 | tee run.log
experiment status workflow.yaml
```

Acompanhe o PBS em outro terminal com `qstat -u "$USER"`. Ao final, confira duas análises JEDI nos horários previstos e uma previsão MPAS entre elas, além da previsão de inicialização. Confira os produtos e logs em `work/` e os horários nos manifests de validação.

### Executar com o controlador desacoplado

Em um caso sem controlador ativo, use estes comandos no lugar da execução em primeiro plano:

```bash
experiment run workflow.yaml --detach
experiment monitor workflow.yaml
```

Ao voltar em outro terminal, ative o mesmo Conda, entre no diretório do caso, carregue `environment.sh` e execute `experiment monitor workflow.yaml` ou `experiment status workflow.yaml`. Fechar o monitor ou a sessão SSH não encerra o controlador desacoplado. O log do controlador fica em `.simpleworkflow/controller.log`. Uma falha no nó de login ainda exige verificar o estado e os jobs PBS antes de retomar.

Se houver falha, rode no diretório do caso:

```bash
diagnose . --no-pbs
```

Use `diagnose .` para incluir a consulta ao PBS. Preserve `run.log`, manifests, scripts e `.simpleworkflow/`. Antes de retomar, confirme que o controlador anterior encerrou e investigue alterações em caminhos, assinaturas e ambiente. O mesmo caso deve manter a instalação e a configuração com que foi iniciado. Consulte o [guia de diagnóstico](diagnostics.md).

## 6. Gerar os diagnósticos científicos

```bash
experiment timing .
experiment plots . --monitoring
```

A saída das figuras vai para `diagnostics/figures/`. Confira o manifesto, `paired_feedback.csv` e os gráficos. Para uma campanha configurada com `--inner-loops 50 100`, exija o feedback da segunda iteração externa com `experiment plots . --monitoring --final-outer 2`. Essa opção exige o grupo `hofx2` nos arquivos IODA. Use o feedback original para os mapas e consulte o [guia de figuras científicas](scientific-plots.md) para filtros, diagnósticos e limitações. O ajuste O−A mede a consistência com as observações usadas na assimilação.

## 7. Criar outra resolução ou duração

Crie um novo destino e repita as verificações das seções 4 e 5 a partir dele. Para o perfil de 60 km, use a malha `x1.163842`, 55 níveis, partições para os 128 ranks da receita, matriz B correspondente e recursos PBS compatíveis. Exemplo de duas análises com passo de 300 s, aplicado à previsão e à trajetória MPAS/JEDI:

```bash
experiment create "$WORKSPACE/experiments/piloto-60km" \
  --workspace "$WORKSPACE" --recipe mpas-jedi-3dvar \
  --resolution 60km --timestep 300 --inner-loops 50 100 \
  --start 2026-01-30T00:00:00Z --duration PT6H

cd "$WORKSPACE/experiments/piloto-60km" && source ./environment.sh
```

O perfil de 60 km aponta, por padrão, para o catálogo compartilhado `/p/projetos/monan_das/share/MONAN-JEDI-Data`. Se os seus recursos de 60 km estiverem em outro local, informe os diretórios corretos com `--mesh` e `--bmatrix` na criação.

Para uma campanha nova, troque `--duration` no momento da criação. O final é inclusivo e o intervalo de análise neste exemplo é de 6 h.

| Duração | Análises | Previsões entre análises |
|---|---:|---:|
| `PT6H` | 2 | 1 |
| `P3D` | 13 | 12 |
| `P7D` | 29 | 28 |
| `P90D` | 361 | 360 |

Use `experiment recipes list` e `experiment recipes show mpas-jedi-3dvar` para examinar a receita. Para outras malhas, configure uma geometria compatível com os dados, as partições e a covariância. Consulte a [configuração de campanhas](configuration/campaign.md) e as [evidências institucionais](https://github.com/GAD-DIMNT-CPTEC/monan-jedi-2026/tree/main/docs/relatorios).
