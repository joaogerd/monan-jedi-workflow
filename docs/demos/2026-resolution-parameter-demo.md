# Demonstração 2026: receitas, parâmetros e preparação de outra resolução

> **Estado:** a execução operacional de 240 km com duas análises foi validada na JACI usando `machine.yaml`. Uma execução de 60 km **ainda não foi demonstrada**: necessita uma configuração científica completa e dados compatíveis. Não utilizar gráficos da rodada de 240 km como se fossem de 60 km.

## O que já é demonstrável sem jobs

A CLI de criação já aceita `--recipe`, `--resolution`, `--config`, `--start`, `--duration`, `--bmatrix` e outros parâmetros, mas **valida** se existe contrato científico compatível. `duration`, `start` e seleção explícita de B para a **mesma malha e níveis** são alterações atualmente suportadas. Mudar timestep, níveis, ciclo ou conjunto de observações requer um perfil completo e os templates correspondentes.

```bash
# Execute no checkout do branch de desenvolvimento:
experiment recipes show mpas-jedi-3dvar
experiment recipes audit mpas-jedi-3dvar --resolution 240km
# Saída esperada: verificações estáticas aprovadas; NÃO prova científica.
experiment recipes audit mpas-jedi-3dvar --resolution 60km
# Saída esperada: BLOCKED, porque o pacote ainda não contém perfil 60km.
```

O comando `audit` é somente leitura e retorna código não-zero se houver bloqueios. Não cria nem executa experimentos.

## Inventário de recursos no site (JACI)

Antes de escolher uma segunda resolução, identifique os **arquivos reais** e seus metadados. Não assuma que `x1.40962` é 60 km, nem deduza a resolução somente da quantidade de células.

```bash
# Exemplos de buscas não destrutivas; substitua as raízes por diretórios reais.
printf 'Mesh root: %s\nB root: %s\n' "$MONAN_MESH_ROOT" "$MONAN_BMATRIX_ROOT"
find "$(dirname "$MONAN_MESH_ROOT")" -maxdepth 5 \
  \( -name '*.invariant.nc' -o -name '*.graph.info.part.*' \) -print 2>/dev/null
find "$(dirname "$MONAN_BMATRIX_ROOT")" -maxdepth 5 \
  \( -name '*.nc' -o -name '*.nc4' \) -print 2>/dev/null | head -80
```

Também verificar: `nCells` da malha, `nVertLevels`, particionamento compatível com MPI, física/tabelas, GFS, matriz B produzida para a configuração e executáveis MPAS-JEDI. Se os recursos científicos não existirem, o fluxo deve bloquear a submissão.

## Exemplo de modificação de parâmetros já suportados

Crie apenas **casos novos**, nunca altere um caso executado:

```bash
MACHINE=/caminho/real/machine.yaml
WORK=/diretorio/real/para/testes

cat > "$WORK/parameters-2026.yaml" <<'YAML'
duration: P1D
timestep: 600
# bmatrix: /caminho/real/para/outra-B-da-mesma-malha-e-niveis
YAML

experiment create "$WORK/demo-parametros-2026" \
  --machine "$MACHINE" \
  --recipe mpas-jedi-3dvar \
  --config "$WORK/parameters-2026.yaml" \
  --start 2026-01-30T00:00:00Z

cd "$WORK/demo-parametros-2026"
source ./environment.sh
experiment check-inputs .
experiment check campaign.yaml
experiment export campaign.yaml
experiment validate workflow.yaml
experiment plan workflow.yaml
```

`P1D` com intervalo de 6 horas e final inclusivo produz **5 análises previstas**, não uma campanha aprovada. `timestep: 600` altera explicitamente `config_dt` nas configurações MPAS de resolução completa (inicial, cíclica, JEDI e outer) **somente na cópia do novo experimento**, preservando a receita instalada e o timestep distinto do inner grid. O passo de tempo deve ser inteiro, positivo e dividir exatamente a duração do ciclo. **Isso não comprova estabilidade numérica nem coerência de todo o núcleo variacional: requer execução e validação científica independente.** Não rode o caso sem verificar que observações, backgrounds, GFS e recursos estão disponíveis em todos os horários. Para demonstrar sem consumir recursos, encerre após `plan`.

## Preparar uma receita independente para outra resolução

O pacote `mpas-jedi-3dvar` mantém o baseline de 240 km imutável. Um novo caso exige uma receita externa com `recipe.yaml`, `README.md` e um `science_source` próprio (por exemplo `profiles/60km/science`), contendo ao menos:

- `jedi.yaml`, `mpas.yaml`, `obs2ioda.yaml`
- `initialization/wps.yaml`, `initialization/mpas_init.yaml`, `initialization/mpas.yaml`
- Namelists, streams, runtime skeleton, links e arquivos de física/observações consistentes com aquela malha.

No `resolution_profiles.60km` declarar `mesh`, `bmatrix`, `mesh_id`, `mpi_ranks`, `levels`, `cycle`, `observations` e `science_source`. Antes de criar o experimento:

```bash
experiment recipes audit /caminho/receita-externa --resolution 60km
experiment recipes show /caminho/receita-externa
```

A auditoria estática detecta referências remanescentes à malha `x1.10242` e inconsistências visíveis de particionamento/quantidade de ranks. **Mesmo uma auditoria limpa não é homologação**: ainda é necessário confirmar as demais configurações científicas, executar WPS/MPAS/JEDI e comparar produtos e diagnósticos.

## Roteiro sugerido para slides

1. **Problema anterior:** instalação científica, fila e configuração de 240 km estavam acopladas.
2. **Melhoria comprovada:** `machine.yaml` externo, isolado da JACI, 24 tarefas de duas análises completadas.
3. **Configurabilidade:** mostrar YAML de duração de 1 dia e `experiment plan`; apontar que a seleção da B é explícita e controlada.
4. **Portabilidade de resolução:** auditoria detecta quando 60 km não tem uma configuração completa, em vez de executar ciência incorreta.
5. **Próximo marco científico:** segunda malha com B e partições verificadas, teste de duas análises, O–B/O–A, função custo e validação meteorológica.

Não apresentar o item 4 como resultado de execução em outra resolução até existir uma rodada real concluída.
