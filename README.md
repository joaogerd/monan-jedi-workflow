# MONAN-JEDI Workflow

Plataforma para criar, executar e diagnosticar experimentos de assimilação de dados com **MPAS-JEDI**, com orquestração por **simpleWorkflow** na JACI. O nome MONAN-JEDI identifica o projeto; a receita de referência atual ainda usa o núcleo MPAS, e a integração com o núcleo MONAN exige validação própria.

> **Versão beta:** `0.3.0b2`. A receita MPAS-JEDI 3DVar/FGAT inclui perfis JACI de 240 e 60 km, com 55 níveis.

## Por onde começar

**[Tutorial oficial — instalação, primeiro experimento, execução e diagnóstico](docs/tutorial.md)** é a referência de uso. Ele explica o significado de cada diretório, os comandos, as entradas, os produtos, como identificar problemas e como não perder uma execução.

Para consultas específicas:

- [Configuração da campanha](docs/configuration/campaign.md): sintaxe **atual** de `campaign.yaml`, datas inclusivas/exclusivas e exportação.
- [Diagnóstico de falhas](docs/diagnostics.md): `diagnose`, causa raiz, logs, PBS e limites da retomada.
- [Figuras científicas](docs/scientific-plots.md): `experiment plots`, O−B/O−A, custos variacionais, continuidade e exportação PNG/PDF/SVG.
- [Referência arquitetural para desenvolvedores](docs/developer/architecture.md): fronteiras entre aplicativos, orquestrador e execução científica.
- [Contribuição ao projeto](CONTRIBUTING.md): testes, mudanças e revisão.
- [Registros de decisões](docs/developer/adr/README.md) e [evidências de validação](docs/validation/): histórico técnico, **não** instruções alternativas de execução.
- [Auditoria da documentação](docs/DOCUMENTATION_AUDIT.md): decisões de limpeza, incompatibilidades removidas e portões antes do merge.

## Instalação

Requer Python 3.10 ou superior. Siga a [instalação em ambiente limpo](docs/tutorial.md#1-instalar-em-um-terminal-novo) para instalar o pacote e o simpleWorkflow. A execução científica usa a instalação WPS, MPAS-JEDI, Obs2IODA e Spack-stack do site.

## Como os componentes se relacionam

```mermaid
flowchart TD
    CREATE["experiment create"]
    CAMPAIGN["campaign.yaml e configurações científicas"]
    CHECK["experiment check"]
    EXPORT["experiment export"]
    WORKFLOW["workflow.yaml"]
    VALIDATE["experiment validate"]
    PLAN["experiment plan"]

    CREATE --> CAMPAIGN --> CHECK --> EXPORT --> WORKFLOW
    WORKFLOW --> VALIDATE --> PLAN --> RUN

    subgraph LOGIN["Nó de login"]
        RUN["experiment run"] --> SWF["simpleWorkflow · controlador Python"]
    end

    SWF <-->|submete e acompanha jobs| PBS["PBS nativo"]
    PBS --> INIT
    PBS --> CYCLES

    subgraph COMPUTE["Nós de computação"]
        INIT["Inicialização com WPS e MPAS"]
        subgraph CYCLES["Ciclos de 6 h"]
            OBS["Obs2IODA"] --> JEDI["JEDI"] --> MPAS["MPAS"]
        end
    end
```

O controlador Python roda no nó de login, de onde os aplicativos submetem e acompanham **jobs PBS nativos** quando necessário. Os nós de computação executam programas e scripts científicos, não o controlador Python.

Os comandos públicos do fluxo novo são `experiment create/check/export/validate/plan/run/status` e `diagnose`. Os aplicativos `obs`, `jedi`, `mpas`, `wps`, `diagnostic(s)` e `campaign` permanecem acessíveis para operações de domínio ou compatibilidade. Não comece pela antiga interface `monan-jedi-workflow campaign create/run`.

## Primeiro experimento científico

Siga o [tutorial da JACI](docs/tutorial.md#2-preparar-um-workspace-isolado) para preparar um workspace, descobrir os recursos científicos e criar um caso de duas análises. O tutorial inclui os comandos de verificação, execução e diagnóstico.

## Quando ocorrer uma falha

No diretório do experimento:

```bash
diagnose . --no-pbs     # somente logs locais, sem contato com PBS
diagnose .              # inclui consulta ao PBS quando disponível
```

O diagnóstico é somente leitura. **Não apague** `.simpleworkflow/`, manifests ou produtos científicos para forçar uma reexecução. O estado `SUCCESS` sozinho não prova que uma retomada manterá a mesma assinatura dos executáveis e do ambiente.

## Critérios para a integração

**Evidência obtida:** campanha independente de sete dias na JACI (30/01–06/02/2026), com 29 análises, 28 previsões entre ciclos, 267 tarefas concluídas e diagnósticos de convergência/consistência observacional. [Relatório institucional M3/M4](https://github.com/GAD-DIMNT-CPTEC/monan-jedi-2026/blob/main/docs/relatorios/M3_7dias_2026-01.md).

**Ainda fora desse escopo:** generalização científica para outras resoluções, warm start, retomada após falhas arbitrárias e verificação independente da previsão. A integração de branches exige testes automáticos e conferência dos comandos de instalação e documentação no commit integrado.
