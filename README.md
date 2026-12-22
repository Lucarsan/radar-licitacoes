# Radar de Licitações — LK Infortech

Sistema que acompanha sozinho as licitações do Ceará (e dos outros estados marcados em Oportunidades) no PNCP, cruza os itens com o catálogo de preços cotados e avisa no Telegram.

## Como funciona

| Peça | Onde roda | O que faz |
|---|---|---|
| **Coletor** (`radar/coletor.py`) | GitHub Actions, a cada 30 min das 6h às 22h | Busca dispensas e pregões do CE com proposta aberta, baixa os itens, cruza com o catálogo, calcula margens, lista os arquivos e manda os alertas |
| **Painel** (`radar/web.py`) | Render (plano grátis) | Radar do dia, licitações acompanhadas (fases, prazos, tarefas), catálogo, fornecedores, conhecimento e ajustes |
| **Banco** | Neon (projeto `radar-licitacoes`) | Tudo fica aqui. As tabelas são criadas e os dados iniciais carregados na primeira execução |

### A conta da margem
- **Margem** = (preço do órgão × (1 − imposto − frete) − custo) ÷ preço do órgão
- **Preço mínimo** = custo ÷ (1 − imposto − frete − margem mínima): o menor lance que ainda dá a margem mínima
- **Margem no preço típico** = a mesma conta usando o preço que costuma vencer na região (histórico do PNCP)
- Imposto, frete e margem mínima são ajustados em *Ajustes* (começa com 7%, 3% e 10%)

### Venda por item ou por grupo
Antes de chamar algo de oportunidade, o radar descobre como a licitação é disputada:
- **Compras.gov.br**: consulta pública dos itens de cada grupo.
- **Outras plataformas e Portal de Compras do Ceará**: lê o edital (ou o termo de participação) no PNCP e procura o critério ("menor preço por item", "por lote/grupo", "global"). Nos termos do Portal do Ceará também lê quais itens formam cada grupo.
- **Ajuste manual** na página da licitação, quando o radar não acertar ou não conseguir ler os lotes.

Na venda por item, conta só os itens com margem. Por grupo ou global, a conta é do **grupo inteiro**: itens com prejuízo descontam e itens sem preço deixam o grupo "a cotar". O radar separa as licitações com a conta confirmada das "possíveis" (lote sem composição ou tipo de disputa não lido), e o alerta do Telegram espera o edital ser lido, a não ser que a licitação feche em menos de 24 h.

### Como o radar reconhece um item
Cada item do catálogo tem combinações de palavras que precisam aparecer na descrição do edital, palavras que impedem o casamento e a embalagem de referência (ex.: caixa com 12, 5 litros, 500 folhas). Quando o edital pede outra embalagem, o custo é convertido e o item aparece com "conferir". Tudo editável na página do item.

### Tabelas de preço dos fornecedores
Quando um fornecedor manda a tabela completa (planilha com código, produto, estoque e preço), ela é importada em *Fornecedores → Importar tabela de preços*, uma por loja. A tabela serve para três coisas:
- **Cotações ligadas**: uma cotação com o código do produto na tabela (e quantas unidades da tabela formam a unidade do item) passa a seguir o preço da tabela sempre que ela é reimportada.
- **Estoque**: na hora de escolher o fornecedor de um item, o radar prefere quem tem estoque para a quantidade pedida.
- **Itens fora do catálogo**: na página da licitação, cada item sem preço mostra os produtos parecidos que os fornecedores têm, com preço e estoque. Também dá para procurar livremente em *Fornecedores → Procurar nas tabelas*.

### Módulos do sistema de governo (`/modulos`)
Acompanha a construção dos 44 módulos do sistema para prefeituras e câmaras e diz quais licitações de sistemas abertas dá para disputar.
- **Estado e requisitos vêm sozinhos do sistema**: o radar lê `manifesto.json` do sistema de governo (endereço em */modulos* ou na variável `MANIFESTO_URL`) a cada rodada do coletor e no botão *Atualizar agora*. O manifesto, gerado pela CI a partir dos testes que passam, traz cada módulo (nome exato do catálogo), o estado (`construcao`, `demonstrar`, `cliente`) e os requisitos cumpridos (texto exato do catálogo, `ok: true`). O que não vier no manifesto fica não feito / não iniciado. Só "tem cliente usando" é marcado à mão, e o manifesto nunca o rebaixa.
- **Requisitos**: os que se repetem nos termos de referência de 2026 (`db/modulos_2026.json.gz`, tirado de 959 TRs do CE). Os "principais" são os pedidos em 4 ou mais TRs.
- **Licitações**: cada licitação aberta da categoria "Software / sistemas / licenças" ganha os módulos que pede (objeto e itens; dá para corrigir à mão). *Pode disputar* = todos prontos; *quase* = falta um.
- **Telegram**: avisa quando uma licitação de sistemas fica disputável, e o resumo da manhã traz a contagem.

## Configuração (uma vez)

1. **Segredos do GitHub** (Settings → Secrets and variables → Actions):
   - `DATABASE_URL`: endereço do banco (Neon → projeto radar-licitacoes → Connect)
   - `TELEGRAM_TOKEN`: token do bot (@BotFather)
   - Variável `PAINEL_URL`: endereço do painel no Render (para os links das mensagens)
2. **Render**: criar pelo Blueprint deste repositório e preencher `DATABASE_URL`, `PAINEL_SENHA` e `TELEGRAM_TOKEN`.
3. Mandar `/start` para o bot no Telegram. Na próxima rodada o radar se conecta sozinho.

Para rodar o coletor na hora: GitHub → Actions → Coletor do radar → Run workflow.
