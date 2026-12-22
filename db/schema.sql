-- Radar de Licitações — esquema do banco (Postgres / Neon)
-- Rodar uma vez. Todas as tabelas usam IF NOT EXISTS para poder rodar de novo sem erro.

-- Configurações gerais (imposto, frete, margem mínima, cidade-base, raio, etc.)
CREATE TABLE IF NOT EXISTS config (
  chave      text PRIMARY KEY,
  valor      jsonb NOT NULL,
  atualizado timestamptz NOT NULL DEFAULT now()
);

-- Municípios com coordenadas (os do Brasil inteiro vêm de db/municipios_br.csv, radar/estados.py)
CREATE TABLE IF NOT EXISTS municipios (
  ibge  text PRIMARY KEY,
  nome  text NOT NULL,
  lat   double precision NOT NULL,
  lon   double precision NOT NULL
);

-- ----------------------------------------------------------------- catálogo
CREATE TABLE IF NOT EXISTS fornecedores (
  id         text PRIMARY KEY,
  nome       text NOT NULL,
  grupo      text,
  local      text,
  telefone   text,
  status     text DEFAULT '',          -- '', call, wait, ok, no
  nota       text,
  frete      text,                     -- resposta sobre tabela de frete
  atualizado timestamptz DEFAULT now()
);

-- Itens que vendemos / queremos vender (os 50 itens de referência e os novos)
CREATE TABLE IF NOT EXISTS itens_catalogo (
  id             text PRIMARY KEY,
  nome           text NOT NULL,
  grupo          text,
  spec           text,                 -- especificação mais pedida nos editais
  unidade        text,                 -- unidade de venda mais comum
  unidade_volume text,
  volume_mes     numeric,              -- volume mensal estimado na região
  dispensas_mes  numeric,
  ref_preco      numeric,              -- mediana homologada (preço que vence)
  ref_p25        numeric,              -- 25% mais baratos
  ref_estimado   numeric,              -- mediana do valor estimado pelos órgãos
  termos         jsonb NOT NULL DEFAULT '[]',  -- [[ "PAPEL","A4" ], [...]]  qualquer grupo casa
  excluir        jsonb NOT NULL DEFAULT '[]',  -- palavras que impedem o casamento
  base_qtd       numeric NOT NULL DEFAULT 1,   -- quantidade na unidade do catálogo (ex.: 12 lápis, 5 litros)
  base_un        text NOT NULL DEFAULT 'UN',   -- UN, L, G, FOLHA, M
  pack_exato     boolean NOT NULL DEFAULT false, -- true: só casa se a embalagem do edital for a mesma
  ativo          boolean NOT NULL DEFAULT true,
  atualizado     timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS orcamentos (
  id              text PRIMARY KEY,
  fornecedor_id   text,
  fornecedor_nome text,
  numero          text,
  data            date,
  validade        date,
  pagamento       text,
  total           numeric,
  obs             text,
  frete_tabela    text,                -- resposta à pergunta da tabela de frete
  criado          timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cotacoes (
  id               text PRIMARY KEY,
  item_id          text REFERENCES itens_catalogo(id) ON DELETE SET NULL,
  fornecedor_id    text,
  fornecedor_nome  text,
  orcamento_id     text,
  data             date,
  produto_cotado   text,
  preco_cotado_txt text,
  custo_unit       numeric,            -- custo na unidade do item de referência
  atende           text,               -- sim, parcial, nao
  obs              text,
  link             text,
  ativo            boolean NOT NULL DEFAULT true,
  criado           timestamptz DEFAULT now()
);
CREATE INDEX IF NOT EXISTS cotacoes_item ON cotacoes(item_id);

-- Tabela de preços completa de cada fornecedor (uma por loja), importada da planilha que ele manda
CREATE TABLE IF NOT EXISTS tabela_fornecedor (
  fornecedor_id text NOT NULL,
  loja          text NOT NULL DEFAULT '',   -- ex.: 'matriz', 'filial 6'
  cod           text NOT NULL,              -- código do produto no fornecedor
  produto       text NOT NULL,
  produto_norm  text,                       -- produto sem acento e em maiúsculas (para busca)
  marca         text,
  estoque       numeric,
  preco         numeric,                    -- preço do produto como descrito (ex.: "C/100UN" = preço do pacote)
  data          date,                       -- data da tabela
  PRIMARY KEY (fornecedor_id, loja, cod)
);

-- Aprendizados das conversas, chats de pregoeiros, exigências por órgão etc.
CREATE TABLE IF NOT EXISTS conhecimento (
  id       serial PRIMARY KEY,
  tema     text NOT NULL,              -- ex.: 'item:papel-a4', 'orgao:IJF', 'fornecedor:duna', 'geral'
  texto    text NOT NULL,
  fonte    text,
  criado   timestamptz DEFAULT now()
);

-- ----------------------------------------------------------------- licitações (PNCP)
CREATE TABLE IF NOT EXISTS compras (
  id              text PRIMARY KEY,    -- numeroControlePNCP
  cnpj            text NOT NULL,
  ano             int  NOT NULL,
  seq             int  NOT NULL,
  numero          text,
  orgao           text,
  unidade         text,
  municipio       text,
  ibge            text,
  uf              text,
  modalidade_id   int,
  modalidade      text,
  disputa         text,
  srp             boolean,
  abertura        timestamp,           -- horário de Brasília, como vem do PNCP
  encerramento    timestamp,
  objeto          text,
  valor_estimado  numeric,
  link_origem     text,
  plataforma      text,
  situacao        text,
  publicado       timestamp,
  atualizado_pncp timestamp,
  itens_ok        boolean NOT NULL DEFAULT false,
  arquivos_ok     boolean NOT NULL DEFAULT false,
  notificado      boolean NOT NULL DEFAULT false,
  descartada      boolean NOT NULL DEFAULT false,
  visto_em        timestamptz DEFAULT now()
);
CREATE INDEX IF NOT EXISTS compras_enc ON compras(encerramento);

CREATE TABLE IF NOT EXISTS compra_itens (
  compra_id      text REFERENCES compras(id) ON DELETE CASCADE,
  numero         int,
  descricao      text,
  quantidade     numeric,
  unidade        text,
  valor_unit_est numeric,
  valor_total    numeric,
  beneficio      text,
  situacao       text,
  catmat         text,
  PRIMARY KEY (compra_id, numero)
);

CREATE TABLE IF NOT EXISTS compra_arquivos (
  compra_id text REFERENCES compras(id) ON DELETE CASCADE,
  seq       int,
  titulo    text,
  tipo      text,
  url       text,
  PRIMARY KEY (compra_id, seq)
);

-- Casamento item da licitação × item do catálogo × melhor cotação
CREATE TABLE IF NOT EXISTS matches (
  compra_id     text,
  item_numero   int,
  catalogo_id   text REFERENCES itens_catalogo(id) ON DELETE CASCADE,
  cotacao_id    text,
  custo_unit    numeric,
  preco_venda   numeric,               -- valor unitário estimado do órgão
  margem        numeric,               -- margem vendendo no valor estimado
  preco_minimo  numeric,               -- menor preço que ainda dá a margem mínima
  preco_ref     numeric,               -- preço que costuma vencer (histórico), já na unidade do edital
  margem_ref    numeric,               -- margem vendendo no preço que costuma vencer
  fator         numeric,               -- conversão de embalagem aplicada ao custo
  lucro_total   numeric,               -- lucro vendendo no estimado × quantidade
  confianca     text,                  -- alta, media, baixa
  alerta        text,                  -- ex.: 'conferir unidade (CAIXA x UNIDADE)'
  calculado     timestamptz DEFAULT now(),
  PRIMARY KEY (compra_id, item_numero, catalogo_id),
  FOREIGN KEY (compra_id, item_numero) REFERENCES compra_itens(compra_id, numero) ON DELETE CASCADE
);

-- ----------------------------------------------------------------- acompanhamento
CREATE TABLE IF NOT EXISTS acompanhamento (
  compra_id  text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE,
  fase       text NOT NULL DEFAULT 'interesse',
  -- interesse, proposta, sessao, habilitacao, homologada, empenho, entregue, pago, perdida, desistiu
  notas      text,
  checklist  jsonb NOT NULL DEFAULT '[]',   -- [{"t": "texto", "ok": false}]
  valor_proposta numeric,
  criado     timestamptz DEFAULT now(),
  atualizado timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS prazos (
  id          serial PRIMARY KEY,
  compra_id   text REFERENCES compras(id) ON DELETE CASCADE,
  titulo      text NOT NULL,
  quando      timestamp NOT NULL,        -- horário de Fortaleza
  feito       boolean NOT NULL DEFAULT false,
  alertas     jsonb NOT NULL DEFAULT '[]' -- marcas dos alertas já enviados: ["24h","2h"]
);

-- Registro de cada rodada do coletor
CREATE TABLE IF NOT EXISTS coletas (
  id          serial PRIMARY KEY,
  inicio      timestamptz DEFAULT now(),
  fim         timestamptz,
  novas       int DEFAULT 0,
  com_match   int DEFAULT 0,
  alertas     int DEFAULT 0,
  erro        text
);

-- ----------------------------------------------------------------- preço vencedor (histórico do PNCP)
-- Cada item homologado no CE que casou com o catálogo, com o preço convertido para a unidade do catálogo
CREATE TABLE IF NOT EXISTS precos_vencedores (
  compra_id     text NOT NULL,
  item_numero   int  NOT NULL,
  catalogo_id   text NOT NULL,
  grupo         text,                -- dispensa | pregao
  data          date,
  municipio     text,
  orgao         text,
  descricao     text,
  unidade       text,
  quantidade    numeric,
  valor_unit    numeric,             -- valor homologado na unidade do edital
  valor_base    numeric,             -- convertido para a unidade do catálogo
  valor_estimado numeric,
  fornecedor    text,
  cnpj_fornecedor text,
  confianca     text,
  PRIMARY KEY (compra_id, item_numero, catalogo_id)
);
CREATE INDEX IF NOT EXISTS pv_cat ON precos_vencedores(catalogo_id, data);

CREATE TABLE IF NOT EXISTS precos_lidos (
  compra_id text PRIMARY KEY,
  lido      timestamptz DEFAULT now()
);

-- Preço que costuma vencer, por item do catálogo e tipo de licitação (dispensa, pregao, todos)
CREATE TABLE IF NOT EXISTS refs (
  catalogo_id text NOT NULL,
  grupo       text NOT NULL,
  mediana     numeric,
  p25         numeric,
  p75         numeric,
  n           int,
  fonte       text,
  atualizado  timestamptz DEFAULT now(),
  PRIMARY KEY (catalogo_id, grupo)
);

-- ----------------------------------------------------------------- participação
CREATE TABLE IF NOT EXISTS participacao (
  compra_id     text NOT NULL REFERENCES compras(id) ON DELETE CASCADE,
  item_numero   int  NOT NULL,
  catalogo_id   text,
  cotacao_id    text,
  preco_inicial numeric,             -- proposta cadastrada na plataforma
  lance_minimo  numeric,             -- não descer abaixo disso na disputa
  preco_final   numeric,             -- valor depois da disputa/negociação
  marca         text,
  modelo        text,
  fornecedor_id text,
  obs           text,
  criado        timestamptz DEFAULT now(),
  PRIMARY KEY (compra_id, item_numero)
);

-- Cofre de documentos de habilitação
CREATE TABLE IF NOT EXISTS documentos (
  id           serial PRIMARY KEY,
  nome         text NOT NULL,
  categoria    text,
  validade     date,
  arquivo      bytea,
  arquivo_nome text,
  mime         text,
  obs          text,
  ordem        int DEFAULT 100,
  atualizado   timestamptz DEFAULT now()
);

-- ----------------------------------------------------------------- raio-X das disputas
CREATE TABLE IF NOT EXISTS observadas (
  compra_id  text PRIMARY KEY,
  motivo     text,
  status     text NOT NULL DEFAULT 'aguardando',   -- aguardando | resultado | analisada
  resumo     text,                                  -- conclusões da análise completa
  criado     timestamptz DEFAULT now(),
  atualizado timestamptz DEFAULT now()
);

-- Resultado oficial por item (PNCP)
CREATE TABLE IF NOT EXISTS resultados_item (
  compra_id   text NOT NULL,
  item_numero int  NOT NULL,
  fornecedor  text,
  cnpj        text,
  porte       text,
  valor_unit  numeric,
  quantidade  numeric,
  data        date,
  situacao    text,
  PRIMARY KEY (compra_id, item_numero, cnpj)
);

-- Quem participou de cada item (plataforma da disputa / ata), preenchido pela leitura completa
CREATE TABLE IF NOT EXISTS participantes (
  id            serial PRIMARY KEY,
  compra_id     text NOT NULL,
  item_numero   int,
  cnpj          text,
  nome          text,
  uf            text,
  porte         text,
  valor_ofertado  numeric,
  valor_final     numeric,
  posicao       int,
  situacao      text,      -- vencedor | desclassificado | inabilitado | não convocado | ...
  motivo        text,
  marca         text,
  modelo        text,
  fonte         text
);
CREATE INDEX IF NOT EXISTS part_compra ON participantes(compra_id, item_numero);

-- Trechos do chat, da ata e observações da disputa
CREATE TABLE IF NOT EXISTS disputa_notas (
  id          serial PRIMARY KEY,
  compra_id   text NOT NULL,
  item_numero int,
  quando      timestamp,
  autor       text,        -- pregoeiro | fornecedor | sistema | análise
  texto       text NOT NULL,
  fonte       text,
  lote        text         -- grupo da disputa (G7), quando a mensagem é do grupo
);

-- Disputa por grupo/lote: o lance vale para o grupo inteiro
CREATE TABLE IF NOT EXISTS disputa_lotes (
  compra_id     text NOT NULL,
  lote          text NOT NULL,      -- G7
  itens         int[],
  estimado      numeric,
  situacao      text,
  vencedor      text,
  vencedor_cnpj text,
  melhor_lance  numeric,
  propostas     jsonb NOT NULL DEFAULT '[]',   -- [{cnpj,nome,uf,me,ofertado,proposta,situacao}]
  PRIMARY KEY (compra_id, lote)
);
