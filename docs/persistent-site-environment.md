# Perfil persistente do site na JACI

Para a primeira instalação, siga o [tutorial em terminal limpo](tutorial.md). Ele lista as variáveis científicas e mostra como criar um perfil isolado.

## Como o perfil é escolhido

| Comando | Perfil |
|---|---|
| `experiment create DEST --workspace DIR` | Lê ou inicializa `DIR/site.yaml`. `DIR` deve existir dentro do projeto JACI identificado por `DEST`. |
| `experiment create DEST` | Lê ou inicializa `site.yaml` na raiz `/p/projetos/<grupo>/<usuário>` inferida de `DEST`. |
| `experiment create DEST --site ARQUIVO` | Usa o perfil explicitamente indicado. |
| `experiment site init --stack STACK --install PREFIXO` | Inicializa o perfil principal na raiz do projeto inferida do diretório atual. Os dois argumentos são opcionais. |
| `experiment site save` | Persiste no perfil principal os caminhos de um ambiente científico verificado e carregado no shell. |

`site init` e `site save` recusam sobrescrever o perfil existente. A via de primeiro uso com `--workspace` mantém o perfil principal separado e ainda procura as instalações no projeto JACI. Em um terminal interativo, a descoberta pode pedir que você escolha o stack e informe caminhos para os recursos ausentes.

## O que fica no arquivo

O perfil registra `stack.root`, `jedi.install_root` e as raízes de dados e bibliotecas no bloco `environment`. Use diretórios absolutos existentes. O manifesto v2 no prefixo de instalação define o setup e os módulos do runtime. O gerador combina o perfil com os parâmetros da receita e grava `science/site.yaml` e `environment.sh` em cada caso. Os caminhos explicitamente configurados no caso prevalecem sobre valores herdados do shell.

Edite o perfil persistente para corrigir **casos novos**. Os casos já criados guardam a configuração resolvida. Para definir recursos PBS por etapa em outro ambiente, consulte [Configurar um novo site computacional](installation/configuring-new-site.md).
