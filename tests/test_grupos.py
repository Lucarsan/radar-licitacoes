"""Grupos das Oportunidades, com objetos reais de janeiro de 2027: cada licitação cai em um grupo só, e nenhuma some."""
import pytest

from radar import grupos, modulos


@pytest.mark.parametrize("objeto, itens, grupo", [
    ("LOCAÇÃO E LICENCIAMENTO DE USO DE SISTEMA INTEGRADO DE GESTÃO PÚBLICA, EM AMBIENTE 100% WEB", "", grupos.ERP),
    # o objeto não diz nada; os itens mostram que é o sistema integrado
    ("LOCAÇÃO DE SOFTWARES", "Contabilidade pública | Folha de pagamento | Patrimônio | Almoxarifado", grupos.ERP),
    ("Aquisição de relógios de ponto eletrônico digital, com tecnologia de reconhecimento facial", "", "Ponto eletrônico"),
    # "suas" não é o SUAS
    ("Solução integrada de controle de frequência dos servidores públicos municipais, composta por software e suas licenças",
     "Folha de pagamento", "Ponto eletrônico"),
    ("Software de Gerenciamento Eletrônico de Documentos (GED) em arquitetura híbrida", "", "Documentos e processos"),
    ("Sistema web de gestão de saúde pública, incluindo hospedagem em nuvem, backup e suas atualizações", "Almoxarifado", "Saúde"),
    ("Sistema informatizado de gestão integrada da Política de Assistência Social", "Prontuário", "Assistência social"),
    ("Infraestrutura computacional em nuvem (IaaS) para a base DRG/OtimizaSUS", "", "Nuvem, backup e segurança"),
    ("Locação do Sistema de Estacionamento Rotativo Regulamentado", "", "Trânsito e estacionamento"),
    ("Licença de uso de software de videoconferência corporativa em nuvem (SaaS)", "", grupos.OUTROS),
    ("", "", grupos.OUTROS),
])
def test_grupo(objeto, itens, grupo):
    assert grupos.grupo(objeto, modulos.modulos_pedidos(objeto, itens), itens) == grupo


def test_todo_modulo_leva_a_um_grupo():
    """Módulo novo no catálogo sem grupo cairia calado em Outros."""
    soltos = [m for m in modulos.REGRAS if grupos.grupo("x", [m]) == grupos.OUTROS and m != "Aplicativo móvel"]
    assert not soltos
    assert grupos.NOMES[-1] == grupos.OUTROS and len(set(grupos.NOMES)) == len(grupos.NOMES)
