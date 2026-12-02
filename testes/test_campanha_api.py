"""A campanha de varejo pela porta da API, e a variação como peça comum.

A escolha que estes testes travam é a do ENDEREÇO: a peça de uma variação é um
arquivo em `pecas/` como qualquer outra, com a variação no nome. É isso que faz
o editor, o refazer e a animação funcionarem numa variação sem que nenhum deles
precise saber o que é uma campanha — e é isso que quebra silenciosamente se
alguém voltar a tratar `formato` como se fosse sempre um id de catálogo.
"""
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from testes.conftest import assinatura_valendo


class FilaEspia:
    def __init__(self):
        self.pedidos = []

    def enfileirar(self, fn, *args, **kwargs):
        self.pedidos.append((fn.__name__, args))
        return f"espiado-{len(self.pedidos)}"


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("REPLICAI_SEGREDO", "segredo-de-teste")
    monkeypatch.delenv("REDIS_URL", raising=False)
    import importlib
    from api import contas, main, trabalhos
    importlib.reload(trabalhos)
    importlib.reload(main)
    main.FILA = FilaEspia()
    conta = assinatura_valendo(
        contas.criar("Teste", "teste@exemplo.com", "senha-bem-comprida"))
    chave = contas.nova_chave(conta, "testes")
    c = TestClient(main.app, headers={"Authorization": f"Bearer {chave}"})
    c.fila = main.FILA
    c.conta = conta
    return c


FORMATOS = ["gdn-300x250", "ig-feed-1x1"]


def peca_montada(formato: str) -> dict:
    return {
        "formato": formato,
        "canvas": {"w": 300, "h": 250},
        "saida": f"{formato}.png",
        "elementos": [
            {"tipo": "texto", "camada": "produto", "texto": "Arroz tipo 1 5kg",
             "box": {"x": 10, "y": 100, "w": 200, "h": 40}},
            {"tipo": "texto", "camada": "preco", "texto": "R$ 24,90",
             "box": {"x": 10, "y": 150, "w": 150, "h": 50}},
        ],
    }


@pytest.fixture
def job_pronto(cliente):
    """Um trabalho com as peças-base já montadas, que é o estado em que uma
    campanha pode começar."""
    from api import trabalhos
    buf = io.BytesIO()
    Image.new("RGB", (1200, 1200), (12, 42, 102)).save(buf, "PNG")
    buf.seek(0)
    r = cliente.post("/jobs", files={"arte": ("kv.png", buf, "image/png")},
                     data={"formatos": ",".join(FORMATOS), "headline": "Oferta"})
    job = r.json()["job"]
    pasta = trabalhos.pasta_do(cliente.conta.id, job)
    (pasta / "pecas").mkdir(parents=True, exist_ok=True)
    for f in FORMATOS:
        (pasta / "pecas" / f"{f}.json").write_text(
            json.dumps(peca_montada(f)), encoding="utf-8")
        (pasta / f"{f}.png").write_bytes(b"png")
    trabalhos.gravar(cliente.conta.id, job, {"status": "pronto", "prontas": FORMATOS})
    return job


DEPARA = [{"coluna": "produto", "alvo": "produto", "tipo": "texto"},
          {"coluna": "preco", "alvo": "preco", "tipo": "preco"}]


def tabela(texto="produto,preco\nArroz 5kg,19.90\nFeijão 1kg,8.49\n"):
    return ("oferta.csv", io.BytesIO(texto.encode("utf-8")), "text/csv")


def enviar(cliente, job, depara=None, arquivo=None):
    return cliente.post(f"/jobs/{job}/campanha",
                        files={"tabela": arquivo or tabela()},
                        data={"depara": json.dumps(depara or DEPARA)})


class TestOEnderecoDaVariacao:
    def test_a_variacao_e_uma_peca_como_as_outras(self, cliente, job_pronto):
        """O editor abre uma variação pelo mesmo endereço de sempre. Sem isto,
        ajustar uma peça de campanha exigiria uma tela paralela."""
        from api import trabalhos
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        peca = peca_montada("ig-feed-1x1")
        peca["elementos"][0]["texto"] = "Feijão carioca 1kg"
        (pasta / "pecas" / "v02--ig-feed-1x1.json").write_text(
            json.dumps(peca), encoding="utf-8")
        r = cliente.get(f"/jobs/{job_pronto}/pecas/v02--ig-feed-1x1")
        assert r.status_code == 200
        assert r.json()["elementos"][0]["texto"] == "Feijão carioca 1kg"

    def test_endereco_torto_nao_vira_caminho(self, cliente, job_pronto):
        """O endereço vem da URL: é por aqui que uma travessia entraria."""
        for mau in ("v01--nao-existe", "v9999--ig-feed-1x1", "..%2F..%2Fetc"):
            r = cliente.get(f"/jobs/{job_pronto}/pecas/{mau}")
            assert r.status_code in (400, 404, 422), mau

    def test_o_formato_sozinho_continua_valendo(self, cliente, job_pronto):
        assert cliente.get(f"/jobs/{job_pronto}/pecas/ig-feed-1x1").status_code == 200


class TestAlvosParaATelaDoDePara:
    def test_devolve_camada_e_texto_de_hoje(self, cliente, job_pronto):
        r = cliente.get(f"/jobs/{job_pronto}/campanha/alvos")
        assert r.status_code == 200
        alvos = r.json()["alvos"]
        assert [a["nome"] for a in alvos] == ["produto", "preco"]
        assert alvos[1]["texto"] == "R$ 24,90"
        assert "preco" in r.json()["tipos"]

    def test_sem_peca_montada_nao_ha_o_que_apontar(self, cliente):
        buf = io.BytesIO()
        Image.new("RGB", (900, 900), "navy").save(buf, "PNG")
        buf.seek(0)
        r = cliente.post("/jobs", files={"arte": ("kv.png", buf, "image/png")},
                         data={"formatos": "gdn-300x250", "headline": "x"})
        job = r.json()["job"]
        assert cliente.get(f"/jobs/{job}/campanha/alvos").status_code == 409


class TestOQueEConferidoAntesDeDesenhar:
    def test_a_campanha_entra_na_fila(self, cliente, job_pronto):
        r = enviar(cliente, job_pronto)
        assert r.status_code == 202, r.text
        assert r.json()["linhas"] == 2
        assert r.json()["pecas"] == 4           # 2 linhas x 2 formatos
        assert cliente.fila.pedidos[-1][0] == "rodar_campanha"

    def test_coluna_que_nao_existe_e_barrada_antes_do_render(self, cliente, job_pronto):
        """Descobrir isso depois de renderizar custa o render de todas."""
        r = enviar(cliente, job_pronto,
                   depara=[{"coluna": "desconto", "alvo": "preco", "tipo": "preco"}])
        assert r.status_code == 422
        assert "desconto" in r.json()["detail"]

    def test_camada_que_nao_existe_e_barrada(self, cliente, job_pronto):
        r = enviar(cliente, job_pronto,
                   depara=[{"coluna": "produto", "alvo": "de-por", "tipo": "texto"}])
        assert r.status_code == 422
        assert "de-por" in r.json()["detail"]

    def test_tabela_vazia_nao_vira_campanha(self, cliente, job_pronto):
        r = enviar(cliente, job_pronto,
                   arquivo=("o.csv", io.BytesIO(b"produto,preco\n"), "text/csv"))
        assert r.status_code == 422

    def test_arquivo_que_nao_e_planilha(self, cliente, job_pronto):
        r = enviar(cliente, job_pronto,
                   arquivo=("oferta.pdf", io.BytesIO(b"%PDF"), "application/pdf"))
        assert r.status_code == 415

    def test_depara_que_nao_e_json(self, cliente, job_pronto):
        r = cliente.post(f"/jobs/{job_pronto}/campanha",
                         files={"tabela": tabela()}, data={"depara": "produto=produto"})
        assert r.status_code == 422

    def test_sem_peca_base_a_campanha_e_recusada(self, cliente):
        """A campanha troca valor na peça que já saiu: sem peça não há o que
        trocar, e rodar levaria a esteira inteira por linha."""
        buf = io.BytesIO()
        Image.new("RGB", (900, 900), "navy").save(buf, "PNG")
        buf.seek(0)
        job = cliente.post("/jobs", files={"arte": ("kv.png", buf, "image/png")},
                           data={"formatos": "gdn-300x250",
                                 "headline": "x"}).json()["job"]
        assert enviar(cliente, job).status_code == 409

    def test_duas_campanhas_no_mesmo_trabalho_nao_se_atropelam(self, cliente, job_pronto):
        assert enviar(cliente, job_pronto).status_code == 202
        from api import trabalhos
        trabalhos.gravar(cliente.conta.id, job_pronto,
                         {"campanha": {"status": "rodando"}})
        assert enviar(cliente, job_pronto).status_code == 409


class TestAFranquiaContaAsVariacoes:
    def test_a_conta_e_linhas_vezes_formatos(self, cliente, job_pronto, monkeypatch):
        """Quarenta produtos em seis formatos são duzentas e quarenta peças, e
        é esse número que tem que bater na porta do plano — não duas."""
        from api import main
        vistos = {}

        def espiar(conta, plano, pecas=0, videos=0, dia_do_ciclo=0):
            vistos["pecas"] = pecas
            return True, ""

        monkeypatch.setattr(main.uso, "cabe", espiar)
        enviar(cliente, job_pronto)
        assert vistos["pecas"] == 4

    def test_franquia_estourada_recusa_antes_de_renderizar(self, cliente, job_pronto,
                                                           monkeypatch):
        from api import main
        monkeypatch.setattr(main.uso, "cabe",
                            lambda *a, **k: (False, "acabou a franquia do plano"))
        r = enviar(cliente, job_pronto)
        assert r.status_code == 402
        assert "franquia" in r.json()["detail"]


class TestRodarACampanha:
    """O worker, sem navegador: o render é trocado por um espião, porque o que
    se testa aqui é a multiplicação, não o desenho."""

    def rodar(self, cliente, job, monkeypatch, texto=None, depara=None):
        from api import tarefas, trabalhos
        desenhadas = []
        monkeypatch.setattr("motor.replica.render_peca",
                            lambda arq, saida: desenhadas.append(saida.name))
        pasta = trabalhos.pasta_do(cliente.conta.id, job)
        tab = pasta / "tabela.csv"
        tab.write_text(texto or "produto,preco\nArroz 5kg,19.90\nFeijão 1kg,8.49\n",
                       encoding="utf-8")
        tarefas.rodar_campanha(cliente.conta.id, job, str(tab),
                               depara or DEPARA, FORMATOS)
        return desenhadas, (trabalhos.ler(cliente.conta.id, job) or {}).get("campanha")

    def test_sai_uma_peca_por_linha_e_formato(self, cliente, job_pronto, monkeypatch):
        desenhadas, estado = self.rodar(cliente, job_pronto, monkeypatch)
        assert sorted(desenhadas) == ["v01--gdn-300x250.png", "v01--ig-feed-1x1.png",
                                      "v02--gdn-300x250.png", "v02--ig-feed-1x1.png"]
        assert estado["status"] == "pronto"
        assert estado["feito"] == 4

    def test_cada_variacao_tem_os_valores_da_linha_dela(self, cliente, job_pronto,
                                                        monkeypatch):
        from api import trabalhos
        self.rodar(cliente, job_pronto, monkeypatch)
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        segunda = json.loads((pasta / "pecas" / "v02--ig-feed-1x1.json")
                             .read_text(encoding="utf-8"))
        por_camada = {e["camada"]: e for e in segunda["elementos"]}
        assert por_camada["produto"]["texto"] == "Feijão 1kg"
        assert por_camada["preco"]["texto"] == "R$ 8,49"

    def test_a_peca_base_nao_e_mexida(self, cliente, job_pronto, monkeypatch):
        """A base é a mesma para as quarenta linhas. Escrever nela faria a
        segunda linha partir da primeira."""
        from api import trabalhos
        self.rodar(cliente, job_pronto, monkeypatch)
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        base = json.loads((pasta / "pecas" / "ig-feed-1x1.json")
                          .read_text(encoding="utf-8"))
        assert base["elementos"][0]["texto"] == "Arroz tipo 1 5kg"

    def test_o_rotulo_e_o_nome_do_produto(self, cliente, job_pronto, monkeypatch):
        """No painel ela reconhece "Feijão 1kg"; "variação 2" não diz nada."""
        _, estado = self.rodar(cliente, job_pronto, monkeypatch)
        assert [v["rotulo"] for v in estado["variacoes"]] == ["Arroz 5kg", "Feijão 1kg"]

    def test_linha_torta_nao_derruba_a_campanha(self, cliente, job_pronto, monkeypatch):
        """`sob consulta` no preço é a planilha de varejo normal. Recusar as
        quarenta por causa da segunda é devolver trabalho nenhum."""
        _, estado = self.rodar(
            cliente, job_pronto, monkeypatch,
            texto="produto,preco\nArroz 5kg,19.90\nMignon,sob consulta\n")
        assert estado["status"] == "pronto"
        assert estado["variacoes"][0]["avisos"] == []
        assert any("não parece preço" in a for a in estado["variacoes"][1]["avisos"])

    def test_o_aviso_da_linha_nao_se_repete_por_formato(self, cliente, job_pronto,
                                                        monkeypatch):
        """"O preço não entrou" é o mesmo nos seis formatos, e repetir seis
        vezes esconde o que de fato é diferente entre eles."""
        _, estado = self.rodar(
            cliente, job_pronto, monkeypatch,
            texto="produto,preco\nMignon,sob consulta\n")
        assert len(estado["variacoes"][0]["avisos"]) == 1

    def test_render_que_falha_vira_falha_daquela_peca_so(self, cliente, job_pronto,
                                                         monkeypatch):
        from api import tarefas, trabalhos

        def as_vezes(arq, saida):
            if "gdn" in saida.name:
                raise RuntimeError("o navegador não respondeu")

        monkeypatch.setattr("motor.replica.render_peca", as_vezes)
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nArroz 5kg,19.90\n", encoding="utf-8")
        tarefas.rodar_campanha(cliente.conta.id, job_pronto, str(tab), DEPARA, FORMATOS)
        estado = (trabalhos.ler(cliente.conta.id, job_pronto) or {})["campanha"]
        assert estado["status"] == "erro"       # só uma linha, e ela falhou em parte
        assert estado["variacoes"][0]["pecas"] == ["v01--ig-feed-1x1"]
        assert "gdn-300x250" in estado["variacoes"][0]["falhas"]

    def test_cada_variacao_entregue_conta_na_fatura(self, cliente, job_pronto,
                                                    monkeypatch):
        """Quarenta produtos em seis formatos são duzentas e quarenta peças
        produzidas. Contar o trabalho uma vez seria entregar 239 de graça."""
        from api import uso
        self.rodar(cliente, job_pronto, monkeypatch)
        eventos = [e for e in uso.eventos(cliente.conta.id) if e.get("tipo") == uso.PECA]
        assert len([e for e in eventos if str(e.get("formato", "")).startswith("v")]) == 4

    def test_sem_peca_base_o_worker_para_e_diz(self, cliente, job_pronto, monkeypatch):
        from api import tarefas, trabalhos
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        for f in FORMATOS:
            (pasta / "pecas" / f"{f}.json").unlink()
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nArroz,9\n", encoding="utf-8")
        tarefas.rodar_campanha(cliente.conta.id, job_pronto, str(tab), DEPARA, FORMATOS)
        estado = (trabalhos.ler(cliente.conta.id, job_pronto) or {})["campanha"]
        assert estado["status"] == "erro"
        assert "antes" in estado["erro"]


class TestAPreviaDeUmaLinha:
    """Uma linha nos seis formatos antes de rodar as quarenta. É o que separa
    descobrir o de-para trocado por um render de descobrir por quarenta."""

    def enviar(self, cliente, job, linha=1, depara=None, texto=None):
        return cliente.post(
            f"/jobs/{job}/campanha/previa",
            files={"tabela": tabela(texto) if texto else tabela()},
            data={"depara": json.dumps(depara or DEPARA), "linha": linha})

    def test_entra_na_fila_com_os_formatos_prontos(self, cliente, job_pronto):
        r = self.enviar(cliente, job_pronto)
        assert r.status_code == 202, r.text
        assert sorted(r.json()["formatos"]) == sorted(FORMATOS)
        assert cliente.fila.pedidos[-1][0] == "prever_campanha"

    def test_a_previa_nao_conta_na_franquia(self, cliente, job_pronto, monkeypatch):
        """Pela mesma razão que ajustar não conta: o que ela paga é a peça
        produzida, não a tentativa de acertar o de-para."""
        from api import main
        chamadas = []
        monkeypatch.setattr(main.uso, "cabe",
                            lambda *a, **k: chamadas.append(k) or (True, ""))
        self.enviar(cliente, job_pronto)
        assert chamadas == []

    def test_linha_que_nao_existe_na_tabela(self, cliente, job_pronto):
        r = self.enviar(cliente, job_pronto, linha=9)
        assert r.status_code == 422
        assert "linha 9" in r.json()["detail"]

    def test_confere_o_de_para_igual_a_campanha(self, cliente, job_pronto):
        """A conferência é uma função só: com ela duplicada, a prévia passaria
        e a campanha recusaria depois — ou o contrário, e aí o erro só
        apareceria em quarenta peças."""
        r = self.enviar(cliente, job_pronto,
                        depara=[{"coluna": "produto", "alvo": "de-por"}])
        assert r.status_code == 422
        assert "de-por" in r.json()["detail"]

    def test_a_previa_nao_atropela_a_campanha(self, cliente, job_pronto, monkeypatch):
        """`v00` é um endereço que nenhuma linha da tabela usa: elas começam
        em 1. Sem isso a prévia viraria a primeira variação, ou sobraria como
        peça fantasma no meio da campanha."""
        from api import tarefas, trabalhos
        desenhadas = []
        monkeypatch.setattr("motor.replica.render_peca",
                            lambda arq, saida: desenhadas.append(saida.name))
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nArroz 5kg,19.90\nFeijão 1kg,8.49\n",
                       encoding="utf-8")
        tarefas.prever_campanha(cliente.conta.id, job_pronto, str(tab), DEPARA,
                                FORMATOS, linha=2)
        assert sorted(desenhadas) == ["v00--gdn-300x250.png", "v00--ig-feed-1x1.png"]
        previa = (trabalhos.ler(cliente.conta.id, job_pronto)
                  or {})["campanha"]["previa"]
        assert previa["status"] == "pronto"
        assert previa["rotulo"] == "Feijão 1kg"
        # a peça da prévia tem os valores da linha 2
        peca = json.loads((pasta / "pecas" / "v00--ig-feed-1x1.json")
                          .read_text(encoding="utf-8"))
        assert peca["elementos"][1]["texto"] == "R$ 8,49"

    def test_a_previa_nao_entra_na_fatura(self, cliente, job_pronto, monkeypatch):
        from api import tarefas, trabalhos, uso
        monkeypatch.setattr("motor.replica.render_peca", lambda arq, saida: None)
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nArroz,9\n", encoding="utf-8")
        tarefas.prever_campanha(cliente.conta.id, job_pronto, str(tab), DEPARA,
                                FORMATOS)
        assert [e for e in uso.eventos(cliente.conta.id)
                if e.get("tipo") == uso.PECA] == []

    def test_a_previa_guardada_nao_apaga_o_resto_da_campanha(self, cliente,
                                                             job_pronto, monkeypatch):
        """A prévia costuma vir DEPOIS de a pessoa já ter ligado as colunas:
        gravar por cima apagaria o de-para que ela acabou de montar."""
        from api import tarefas, trabalhos
        monkeypatch.setattr("motor.replica.render_peca", lambda arq, saida: None)
        trabalhos.gravar(cliente.conta.id, job_pronto,
                         {"campanha": {"depara": DEPARA, "colunas": ["produto"]}})
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nArroz,9\n", encoding="utf-8")
        tarefas.prever_campanha(cliente.conta.id, job_pronto, str(tab), DEPARA,
                                FORMATOS)
        estado = (trabalhos.ler(cliente.conta.id, job_pronto) or {})["campanha"]
        assert estado["depara"] == DEPARA
        assert estado["previa"]["status"] == "pronto"


class TestSubirATabelaAntesDeLigar:
    """A tela do de-para precisa das colunas e de um exemplo antes de a pessoa
    ligar qualquer coisa: ligar "coluna 3" às cegas é o mesmo que não ligar."""

    def test_devolve_colunas_exemplo_e_palpite(self, cliente, job_pronto):
        r = cliente.post(f"/jobs/{job_pronto}/campanha/tabela",
                         files={"tabela": tabela(
                             "produto,preco,foto\nArroz 5kg,19.90,http://x/a.png\n")})
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["colunas"] == ["produto", "preco", "foto"]
        assert d["linhas"] == 1
        assert d["exemplo"]["produto"] == "Arroz 5kg"
        assert d["tipos"] == {"produto": "texto", "preco": "preco", "foto": "imagem"}

    def test_o_palpite_nao_decide_sozinho(self, cliente, job_pronto):
        """Coluna de nome neutro com dinheiro dentro é preço; coluna de nome
        de preço sem número nenhum NÃO é — e nos dois casos quem confirma é
        quem assina, na tela."""
        from api.campanha import palpite_de_tipo
        assert palpite_de_tipo("coluna c", ["R$ 19,90", "8,49"]) == "preco"
        assert palpite_de_tipo("preço", ["sob consulta", "a combinar"]) == "texto"
        assert palpite_de_tipo("imagem do produto", ["a.png"]) == "imagem"
        assert palpite_de_tipo("descrição", ["Arroz tipo 1"]) == "texto"

    def test_a_tabela_guardada_serve_a_previa_sem_subir_de_novo(self, cliente,
                                                                job_pronto):
        """Subir o mesmo arquivo cinco vezes para acertar um de-para é o tipo
        de atrito que faz a pessoa desistir da ferramenta."""
        cliente.post(f"/jobs/{job_pronto}/campanha/tabela",
                     files={"tabela": tabela()})
        r = cliente.post(f"/jobs/{job_pronto}/campanha/previa",
                         data={"depara": json.dumps(DEPARA), "linha": 2})
        assert r.status_code == 202, r.text

    def test_sem_tabela_nenhuma_a_campanha_diz_isso(self, cliente, job_pronto):
        r = cliente.post(f"/jobs/{job_pronto}/campanha",
                         data={"depara": json.dumps(DEPARA)})
        assert r.status_code == 422
        assert "tabela" in r.json()["detail"]


class TestOQueATelaDeClicarRecebe:
    def test_vem_o_tamanho_da_peca_para_pousar_as_areas(self, cliente, job_pronto):
        """Sem o canvas não dá para pôr as áreas clicáveis em cima da imagem:
        a caixa do elemento está em pixels da peça, e a imagem na tela está
        em outro tamanho."""
        d = cliente.get(f"/jobs/{job_pronto}/campanha/alvos").json()
        assert d["canvas"] == {"w": 300, "h": 250}
        assert d["saida"].endswith(".png")
        assert d["alvos"][0]["box"]["w"] == 200


class TestOTextoQueNaoCoube:
    """O defeito número um da campanha por planilha, e ele não aparece na linha
    da tabela: "Arroz 5kg" e "Detergente líquido concentrado neutro 500ml"
    entram na mesma caixa, e só o segundo invade o preço. Quem vê é o
    navegador, na hora de desenhar — o relatório já dizia, era a campanha que
    não lia."""

    def relatorio(self, pasta, peca_id, quais):
        """Um relatório de render como o navegador devolve."""
        (pasta / "pecas" / f"{peca_id}.report.json").write_text(
            json.dumps({"ready": True,
                        "elementos": [{"overflow": "1" if i in quais else "0"}
                                      for i in range(4)]}), encoding="utf-8")

    def test_volta_o_nome_da_camada_e_nao_o_numero(self, cliente, job_pronto):
        from api import campanha, trabalhos
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        self.relatorio(pasta, "v01--gdn-300x250", {0})
        assert campanha.o_que_nao_coube(
            pasta, "v01--gdn-300x250", peca_montada("gdn-300x250")) == ["produto"]

    def test_sem_relatorio_nao_inventa(self, cliente, job_pronto):
        from api import campanha, trabalhos
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        assert campanha.o_que_nao_coube(pasta, "v09--ig-feed-1x1",
                                        peca_montada("ig-feed-1x1")) == []

    def test_a_campanha_marca_so_o_formato_apertado(self, cliente, job_pronto,
                                                    monkeypatch):
        """Quase nunca é em todos os formatos: dizer "não coube" sem dizer onde
        manda a pessoa abrir as seis peças para achar a que está errada."""
        from api import tarefas, trabalhos
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)

        def desenhar(arq, saida):
            # só o 300x250 aperta, como na peça de verdade
            self.relatorio(pasta, arq.stem, {0} if "gdn" in arq.stem else set())

        monkeypatch.setattr("motor.replica.render_peca", desenhar)
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nDetergente concentrado neutro 500ml,3.29\n",
                       encoding="utf-8")
        tarefas.rodar_campanha(cliente.conta.id, job_pronto, str(tab), DEPARA, FORMATOS)
        v = (trabalhos.ler(cliente.conta.id, job_pronto))["campanha"]["variacoes"][0]
        assert v["apertadas"] == {"gdn-300x250": ["produto"]}

    def test_a_previa_marca_igual(self, cliente, job_pronto, monkeypatch):
        from api import tarefas, trabalhos
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        monkeypatch.setattr("motor.replica.render_peca",
                            lambda arq, saida: self.relatorio(pasta, arq.stem, {1}))
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nArroz,19.90\n", encoding="utf-8")
        tarefas.prever_campanha(cliente.conta.id, job_pronto, str(tab), DEPARA, FORMATOS)
        pv = (trabalhos.ler(cliente.conta.id, job_pronto))["campanha"]["previa"]
        assert pv["apertadas"] == {f: ["preco"] for f in FORMATOS}

    def test_peca_que_coube_nao_e_marcada(self, cliente, job_pronto, monkeypatch):
        from api import tarefas, trabalhos
        pasta = trabalhos.pasta_do(cliente.conta.id, job_pronto)
        monkeypatch.setattr("motor.replica.render_peca",
                            lambda arq, saida: self.relatorio(pasta, arq.stem, set()))
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nArroz,19.90\n", encoding="utf-8")
        tarefas.rodar_campanha(cliente.conta.id, job_pronto, str(tab), DEPARA, FORMATOS)
        v = (trabalhos.ler(cliente.conta.id, job_pronto))["campanha"]["variacoes"][0]
        assert v["apertadas"] == {}


class TestOPacoteTrazACampanha:
    """Quem rodou 228 peças baixava as 6 da arte-base e achava que a campanha
    não tinha saído."""

    def preparar(self, cliente, job, monkeypatch):
        from api import tarefas, trabalhos
        pasta = trabalhos.pasta_do(cliente.conta.id, job)
        monkeypatch.setattr("motor.replica.render_peca",
                            lambda arq, saida: saida.write_bytes(b"png"))
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nArroz tipo 1 5kg,19.90\n"
                       "Feijão carioca 1kg,8.49\n", encoding="utf-8")
        tarefas.rodar_campanha(cliente.conta.id, job, str(tab), DEPARA, FORMATOS)
        return pasta

    def test_as_variacoes_entram_no_zip(self, cliente, job_pronto, monkeypatch):
        import io as _io, zipfile
        self.preparar(cliente, job_pronto, monkeypatch)
        r = cliente.get(f"/jobs/{job_pronto}/zip")
        assert r.status_code == 200
        dentro = zipfile.ZipFile(_io.BytesIO(r.content)).namelist()
        assert len([n for n in dentro if n.endswith(".png")]) >= 4

    def test_cada_produto_na_sua_pasta(self, cliente, job_pronto, monkeypatch):
        """`v03--ig-feed-1x1.png` solto no meio de 228 arquivos não diz de que
        produto é. Agrupado, o pacote vai para o cliente sem reorganizar."""
        import io as _io, zipfile
        self.preparar(cliente, job_pronto, monkeypatch)
        dentro = zipfile.ZipFile(_io.BytesIO(
            cliente.get(f"/jobs/{job_pronto}/zip").content)).namelist()
        assert "01-arroz-tipo-1-5kg/ig-feed-1x1.png" in dentro
        assert "02-feijao-carioca-1kg/gdn-300x250.png" in dentro

    def test_nome_de_produto_nao_vira_caminho(self, cliente, job_pronto, monkeypatch):
        """O rótulo vem da planilha, que é texto de fora."""
        from api import main
        estado = {"campanha": {"variacoes": [
            {"linha": 1, "rotulo": "../../etc/passwd", "pecas": ["v01--ig-feed-1x1"]}]}}
        onde = main._pastas_da_campanha(estado)
        for destino in onde.values():
            assert ".." not in destino
            assert destino.count("/") == 1


class TestAnimarUmaVariacao:
    """`prontas` quer dizer "a arte saiu nestes formatos", e é isso que a grade
    de formatos mostra. Mas animar, refazer o fundo e abrir no editor valem
    para qualquer peça ENTREGUE — e a variação é uma peça entregue."""

    def com_campanha(self, cliente, job, monkeypatch):
        from api import tarefas, trabalhos
        monkeypatch.setattr("motor.replica.render_peca",
                            lambda arq, saida: saida.write_bytes(b"png"))
        pasta = trabalhos.pasta_do(cliente.conta.id, job)
        tab = pasta / "tabela.csv"
        tab.write_text("produto,preco\nArroz tipo 1 5kg,19.90\n", encoding="utf-8")
        tarefas.rodar_campanha(cliente.conta.id, job, str(tab), DEPARA, FORMATOS)

    def test_a_variacao_entra_nas_pecas_entregues(self, cliente, job_pronto,
                                                  monkeypatch):
        from api import main, trabalhos
        self.com_campanha(cliente, job_pronto, monkeypatch)
        entregues = main.pecas_entregues(trabalhos.ler(cliente.conta.id, job_pronto))
        assert "v01--ig-feed-1x1" in entregues
        assert "ig-feed-1x1" in entregues          # a arte-base continua lá

    def test_animar_uma_variacao_nao_e_recusado(self, cliente, job_pronto,
                                                monkeypatch):
        """Antes o servidor recusava um endereço que ele mesmo acabara de
        produzir."""
        from api import animacao
        monkeypatch.setattr(animacao, "instalado", lambda: True)
        self.com_campanha(cliente, job_pronto, monkeypatch)
        r = cliente.post(f"/jobs/{job_pronto}/animar",
                         data={"formatos": "v01--ig-feed-1x1", "preset": "editorial",
                               "segundos": 5})
        assert r.status_code == 202, r.text

    def test_sem_lista_anima_so_a_arte_base(self, cliente, job_pronto, monkeypatch):
        """Numa campanha de 228 peças, "animar tudo" por omissão são 228
        vídeos — e vídeo sai do saldo."""
        from api import animacao
        monkeypatch.setattr(animacao, "instalado", lambda: True)
        self.com_campanha(cliente, job_pronto, monkeypatch)
        cliente.post(f"/jobs/{job_pronto}/animar",
                     data={"preset": "editorial", "segundos": 5})
        from api import trabalhos
        pedidos = (trabalhos.ler(cliente.conta.id, job_pronto))["video"]["formatos"]
        assert sorted(pedidos) == sorted(FORMATOS)

    def test_endereco_inventado_continua_recusado(self, cliente, job_pronto,
                                                  monkeypatch):
        from api import animacao
        monkeypatch.setattr(animacao, "instalado", lambda: True)
        self.com_campanha(cliente, job_pronto, monkeypatch)
        r = cliente.post(f"/jobs/{job_pronto}/animar",
                         data={"formatos": "v99--ig-feed-1x1", "preset": "editorial",
                               "segundos": 5})
        assert r.status_code == 422


class TestPecaBaseComVariacao:
    """O quarto modo: a planilha entra ANTES de rodar e a campanha vem
    emendada na mesma passada.

    Antes disto a campanha só existia depois da entrega, atrás de um menu no
    rodapé: "não consegui ver onde subo a tabela". Quem chega com quarenta
    produtos na mão não pensa em duas etapas; pensa "é esta arte, com estes
    produtos, nestes formatos".
    """

    @staticmethod
    def rascunho_de(cliente, com_camadas=True):
        """Um rascunho: arte subida, formatos ainda não escolhidos.

        Sem formatos no envio o trabalho fica em rascunho, que é a fase em que
        a planilha entra. Quem decide se há camadas é a extensão da arte
        guardada, e não o conteúdo do arquivo — por isso dá para trocar o nome
        em vez de montar um PSD de verdade só para este teste.
        """
        from api import trabalhos
        buf = io.BytesIO()
        Image.new("RGB", (900, 900), (30, 30, 60)).save(buf, "PNG")
        buf.seek(0)
        r = cliente.post("/jobs", files={"arte": ("kv.png", buf, "image/png")})
        assert r.status_code in (200, 202), r.text
        job = r.json()["job"]
        if com_camadas:
            pasta = trabalhos.pasta_do(cliente.conta.id, job)
            (pasta / "kv.psd").write_bytes(b"8BPS")
            trabalhos.gravar(cliente.conta.id, job, {"arte": "kv.psd"})
        return job

    @pytest.fixture
    def rascunho(self, cliente):
        return self.rascunho_de(cliente)

    def subir_tabela(self, cliente, job, texto=None):
        return cliente.post(f"/jobs/{job}/campanha/tabela",
                            files={"tabela": tabela(texto) if texto else tabela()})

    def test_sem_tabela_a_variacao_nao_roda(self, cliente, rascunho):
        """Deixar passar entregaria a arte-base sozinha com cara de campanha."""
        r = cliente.post(f"/jobs/{rascunho}/rodar",
                         data={"formatos": ",".join(FORMATOS), "modo": "com",
                               "variacao": "1"})
        assert r.status_code == 409
        assert "tabela" in r.json()["detail"]

    def test_a_tabela_vai_junto_para_a_esteira(self, cliente, rascunho):
        """Um pedido só: quem desdobra recebe a planilha e emenda a campanha."""
        assert self.subir_tabela(cliente, rascunho).status_code == 200
        r = cliente.post(f"/jobs/{rascunho}/rodar",
                         data={"formatos": ",".join(FORMATOS), "modo": "com",
                               "variacao": "1"})
        assert r.status_code == 202, r.text
        nome, args = cliente.fila.pedidos[-1]
        assert nome == "processar"
        assert str(args[-1]).endswith("tabela.csv"), args

    def test_o_trabalho_fica_marcado_como_variacao(self, cliente, rascunho):
        from api import trabalhos
        self.subir_tabela(cliente, rascunho)
        cliente.post(f"/jobs/{rascunho}/rodar",
                     data={"formatos": ",".join(FORMATOS), "modo": "com",
                           "variacao": "1"})
        assert trabalhos.ler(cliente.conta.id, rascunho)["variacao"] is True

    def test_a_conta_de_pecas_inclui_as_linhas(self, cliente, rascunho):
        """2 formatos e 2 produtos são 6 peças, não 2: a arte-base sai nos
        dois, e cada linha sai nos dois. Cobrar e avisar pelo número errado é
        descobrir o certo na centésima peça."""
        self.subir_tabela(cliente, rascunho)
        r = cliente.post(f"/jobs/{rascunho}/rodar",
                         data={"formatos": ",".join(FORMATOS), "modo": "com",
                               "variacao": "1"})
        assert r.json()["pecas"] == len(FORMATOS) * 3
        assert r.json()["linhas"] == 2

    def test_sem_variacao_nada_muda(self, cliente, rascunho):
        """A tabela guardada não faz campanha sozinha: quem pede é o modo."""
        self.subir_tabela(cliente, rascunho)
        r = cliente.post(f"/jobs/{rascunho}/rodar",
                         data={"formatos": ",".join(FORMATOS), "modo": "com"})
        assert r.status_code == 202
        nome, args = cliente.fila.pedidos[-1]
        assert nome == "processar" and args[-1] == ""
        assert r.json()["pecas"] == len(FORMATOS)

    def test_arte_achatada_nao_faz_variacao(self, cliente):
        """Sem camadas não há onde trocar produto e preço. A tela já esconde o
        modo; a porta recusa de novo, porque a tela não é a única entrada."""
        job = self.rascunho_de(cliente, com_camadas=False)
        self.subir_tabela(cliente, job)
        r = cliente.post(f"/jobs/{job}/rodar",
                         data={"formatos": ",".join(FORMATOS), "modo": "com",
                               "variacao": "1"})
        assert r.status_code == 422
        assert "PSD" in r.json()["detail"]

    def test_o_plano_recusa_pela_campanha_inteira(self, cliente, rascunho,
                                                  monkeypatch):
        """A franquia tem de ser medida pelas 6, não pelas 2 da arte-base."""
        from api import main as m
        monkeypatch.setattr(m.uso, "cabe",
                            lambda *a, **k: (k.get("pecas", 0) <= 3, "não cabe"))
        self.subir_tabela(cliente, rascunho)
        r = cliente.post(f"/jobs/{rascunho}/rodar",
                         data={"formatos": ",".join(FORMATOS), "modo": "com",
                               "variacao": "1"})
        assert r.status_code == 402


class TestATabelaGuardadaVolta:
    """Ela sobe uma vez, no começo. Pedir o arquivo de novo na tela do de-para
    é mandar escolher o mesmo arquivo, da mesma pasta, para o mesmo trabalho."""

    def test_devolve_colunas_exemplo_e_palpite(self, cliente, job_pronto):
        cliente.post(f"/jobs/{job_pronto}/campanha/tabela",
                     files={"tabela": tabela()})
        r = cliente.get(f"/jobs/{job_pronto}/campanha/tabela")
        assert r.status_code == 200
        d = r.json()
        assert d["colunas"] == ["produto", "preco"]
        assert d["linhas"] == 2
        assert d["exemplo"]["produto"] == "Arroz 5kg"
        assert d["tipos"]["preco"] == "preco"

    def test_sem_tabela_diz_que_nao_ha(self, cliente, job_pronto):
        assert cliente.get(f"/jobs/{job_pronto}/campanha/tabela").status_code == 404

    def test_o_depara_ja_adivinhado_volta_junto(self, cliente, job_pronto):
        """Quem abre o apontar depois de a máquina ter casado o que deu já
        encontra o palpite marcado, e corrige em vez de começar do zero."""
        from api import trabalhos
        cliente.post(f"/jobs/{job_pronto}/campanha/tabela",
                     files={"tabela": tabela()})
        trabalhos.gravar(cliente.conta.id, job_pronto, {"campanha": {
            **(trabalhos.ler(cliente.conta.id, job_pronto)["campanha"]),
            "depara": DEPARA}})
        assert cliente.get(f"/jobs/{job_pronto}/campanha/tabela").json()["depara"] == DEPARA


class TestAEmendaDaCampanha:
    """O que acontece entre a arte-base ficar pronta e as variações saírem.

    É aqui que o pedido único se decide: ou a planilha casa com as camadas e a
    campanha corre sem perguntar nada, ou ela PARA com as peças-base na mão e
    a tela abre o apontar. O que não pode é rodar no palpite: quarenta peças
    com a coluna no lugar errado têm a mesma cara de peça pronta que as certas,
    e isso só se descobre no cliente.
    """

    def preparar(self, cliente, job, texto):
        from api import trabalhos
        tab = trabalhos.pasta_do(cliente.conta.id, job) / "tabela.csv"
        tab.write_text(texto, encoding="utf-8")
        return str(tab)

    def espiar_campanha(self, monkeypatch):
        from api import tarefas
        chamadas = []
        monkeypatch.setattr(tarefas, "rodar_campanha",
                            lambda *a, **k: chamadas.append((a, k)))
        return chamadas

    def test_casou_tudo_entao_roda_sem_perguntar(self, cliente, job_pronto,
                                                 monkeypatch):
        from api import tarefas
        chamadas = self.espiar_campanha(monkeypatch)
        tab = self.preparar(cliente, job_pronto,
                            "produto,preco\nArroz,19.90\nFeijão,8.49\n")
        tarefas.emendar_campanha(cliente.conta.id, job_pronto, tab, FORMATOS)
        assert len(chamadas) == 1
        ligacoes = chamadas[0][0][3]
        assert {l["coluna"]: l["alvo"] for l in ligacoes} == {
            "produto": "produto", "preco": "preco"}

    def test_nao_casou_nada_entao_para_e_pergunta(self, cliente, job_pronto,
                                                  monkeypatch):
        from api import tarefas, trabalhos
        chamadas = self.espiar_campanha(monkeypatch)
        tab = self.preparar(cliente, job_pronto, "col a,col b\nArroz,19.90\n")
        tarefas.emendar_campanha(cliente.conta.id, job_pronto, tab, FORMATOS)
        assert chamadas == [], "rodou no escuro"
        cp = trabalhos.ler(cliente.conta.id, job_pronto)["campanha"]
        assert cp["status"] == "perguntar"
        assert cp["colunas"] == ["col a", "col b"]

    def test_a_coluna_que_sobrou_nao_para_mas_e_dita(self, cliente, job_pronto,
                                                     monkeypatch):
        """SKU e código de barras não têm lugar na arte e não deviam ter."""
        from api import tarefas
        chamadas = self.espiar_campanha(monkeypatch)
        tab = self.preparar(cliente, job_pronto,
                            "produto,preco,sku\nArroz,19.90,71234\n")
        tarefas.emendar_campanha(cliente.conta.id, job_pronto, tab, FORMATOS)
        assert len(chamadas) == 1
        assert chamadas[0][0][5] == ["sku"]

    def test_o_que_sobrou_vira_aviso_da_campanha(self, cliente, job_pronto):
        """Calado, o que acontece é a pessoa procurar na peça um preço
        promocional que nunca foi aplicado."""
        from api import tarefas, trabalhos
        tab = self.preparar(cliente, job_pronto, "produto,preco\nArroz,19.90\n")
        tarefas.rodar_campanha(cliente.conta.id, job_pronto, tab,
                               DEPARA, [], sobraram=["preço promocional"])
        avisos = trabalhos.ler(cliente.conta.id, job_pronto)["campanha"]["avisos"]
        assert any("preço promocional" in a for a in avisos)

    def test_tabela_ilegivel_nao_deixa_o_trabalho_mudo(self, cliente, job_pronto,
                                                       monkeypatch):
        from api import tarefas, trabalhos
        self.espiar_campanha(monkeypatch)
        tarefas.emendar_campanha(cliente.conta.id, job_pronto,
                                 "/nao/existe/tabela.csv", FORMATOS)
        cp = trabalhos.ler(cliente.conta.id, job_pronto)["campanha"]
        assert cp["status"] == "erro" and cp["erro"]


class TestOExemploDePlanilha:
    """Quem nunca fez uma planilha de campanha não precisa de um parágrafo
    explicando que a coluna se chama como a camada: precisa de um arquivo que
    abre no Excel."""

    def test_o_exemplo_baixa(self, cliente):
        r = cliente.get("/exemplo-de-tabela.csv")
        assert r.status_code == 200
        assert "produto" in r.text and "preço" in r.text

    def test_e_o_exemplo_e_uma_tabela_que_eu_leio(self, cliente, tmp_path):
        """Entregar de exemplo uma planilha que a própria ferramenta recusa
        seria o pior primeiro passo possível."""
        from api import campanha
        arq = tmp_path / "exemplo.csv"
        arq.write_bytes(cliente.get("/exemplo-de-tabela.csv").content)
        lida = campanha.ler_tabela(arq)
        assert len(lida.linhas) >= 3
        assert "produto" in lida.colunas
