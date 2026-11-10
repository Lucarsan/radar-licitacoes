# Radar de Licitações — LK Infortech

Sistema que acompanha sozinho as licitações do Ceará no PNCP, cruza os itens com o catálogo de preços cotados e avisa no Telegram.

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

### Como o radar reconhece um item
Cada item do catálogo tem combinações de palavras que precisam aparecer na descrição do edital, palavras que impedem o casamento e a embalagem de referência (ex.: caixa com 12, 5 litros, 500 folhas). Quando o edital pede outra embalagem, o custo é convertido e o item aparece com "conferir". Tudo editável na página do item.

## Configuração (uma vez)

1. **Segredos do GitHub** (Settings → Secrets and variables → Actions):
   - `DATABASE_URL`: endereço do banco (Neon → projeto radar-licitacoes → Connect)
   - `TELEGRAM_TOKEN`: token do bot (@BotFather)
   - Variável `PAINEL_URL`: endereço do painel no Render (para os links das mensagens)
2. **Render**: criar pelo Blueprint deste repositório e preencher `DATABASE_URL`, `PAINEL_SENHA` e `TELEGRAM_TOKEN`.
3. Mandar `/start` para o bot no Telegram. Na próxima rodada o radar se conecta sozinho.

Para rodar o coletor na hora: GitHub → Actions → Coletor do radar → Run workflow.
