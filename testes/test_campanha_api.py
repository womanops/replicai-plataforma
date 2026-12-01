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
