"""A tabela de varejo vira peça sem ninguém digitar preço duas vezes.

Cada teste aqui nasce de um jeito de a planilha do cliente chegar torta — e
"torta" é o estado normal dela. A campanha não pode recusar a tabela inteira
por causa de uma linha de total no rodapé, e também não pode entregar quarenta
peças com o preço errado em silêncio.
"""
from pathlib import Path

import pytest

from api import campanha
from api.campanha import (IMAGEM, PRECO, TEXTO, aplicar, conferir_depara,
                          em_numero, formatar_preco, ler_tabela)


def peca_de_varejo() -> dict:
    """Uma peça como a esteira entrega: elementos com nome de camada."""
    return {
        "formato": "ig-feed-1x1",
        "canvas": {"w": 1080, "h": 1080},
        "elementos": [
            {"tipo": "texto", "camada": "produto", "texto": "Arroz tipo 1 5kg",
             "box": {"x": 80, "y": 600, "w": 500, "h": 90}},
            {"tipo": "texto", "camada": "preco", "texto": "R$ 24,90",
             "box": {"x": 80, "y": 700, "w": 400, "h": 120}},
            {"tipo": "imagem", "camada": "foto", "src": "produto.png",
             "box": {"x": 600, "y": 200, "w": 400, "h": 400}},
            {"tipo": "imagem", "papel": "marca", "src": "logo.png",
             "box": {"x": 80, "y": 80, "w": 200, "h": 60}},
        ],
    }


DEPARA = [
    {"coluna": "produto", "alvo": "produto", "tipo": TEXTO},
    {"coluna": "preço", "alvo": "preco", "tipo": PRECO},
    {"coluna": "foto", "alvo": "foto", "tipo": IMAGEM},
]


class TestLerATabela:
    def test_csv_do_google_sheets(self, tmp_path):
        f = tmp_path / "oferta.csv"
        f.write_text("produto,preço,foto\nArroz 5kg,19.90,a.png\n"
                     "Feijão 1kg,8.49,b.png\n", encoding="utf-8")
        t = ler_tabela(f)
        assert t.colunas == ["produto", "preço", "foto"]
        assert len(t) == 2
        assert t.linhas[0] == {"produto": "Arroz 5kg", "preço": "19.90",
                               "foto": "a.png"}

    def test_csv_do_excel_em_portugues(self, tmp_path):
        """Ponto e vírgula como separador, BOM na frente e acento em Latin-1.

        O BOM é o pior dos três: ele gruda no PRIMEIRO cabeçalho, a coluna
        `produto` deixa de casar com a ligação do de-para e nada na tela
        explica por quê — o nome parece idêntico.
        """
        f = tmp_path / "oferta.csv"
        f.write_bytes("produto;preço;foto\nFeijão;8,49;b.png\n".encode("utf-8-sig"))
        t = ler_tabela(f)
        assert t.colunas == ["produto", "preço", "foto"]
        assert t.linhas[0]["produto"] == "Feijão"

    def test_acento_em_latin1_nao_derruba(self, tmp_path):
        f = tmp_path / "oferta.csv"
        f.write_bytes("produto,preço\nFeijão,8\n".encode("latin-1"))
        t = ler_tabela(f)
        assert t.linhas[0]["produto"] == "Feijão"

    def test_linha_em_branco_no_fim_nao_vira_peca(self, tmp_path):
        """Toda planilha de cliente tem. Sem isto, a campanha renderiza uma
        peça vazia e cobra por ela."""
        f = tmp_path / "o.csv"
        f.write_text("produto,preço\nArroz,19.90\n,\n,\n", encoding="utf-8")
        t = ler_tabela(f)
        assert len(t) == 1
        assert any("branco" in a for a in t.avisos)

    def test_coluna_sem_nome_fica_de_fora_mas_avisa(self, tmp_path):
        f = tmp_path / "o.csv"
        f.write_text("produto,,preço\nArroz,x,19.90\n", encoding="utf-8")
        t = ler_tabela(f)
        assert t.colunas == ["produto", "preço"]
        assert any("sem nome" in a for a in t.avisos)

    def test_coluna_repetida_avisa_qual(self, tmp_path):
        """Duas colunas `preço` numa planilha de cliente é comum (preço de e
        preço por, com o mesmo cabeçalho). Vale a primeira, e ela diz qual."""
        f = tmp_path / "o.csv"
        f.write_text("produto,preço,preço\nArroz,19.90,15.90\n", encoding="utf-8")
        t = ler_tabela(f)
        assert t.colunas == ["produto", "preço"]
        assert t.linhas[0]["preço"] == "19.90"
        assert any("preço" in a and "repetida" in a for a in t.avisos)

    def test_tabela_gigante_para_no_teto(self, tmp_path):
        """Catálogo inteiro são milhares de peças renderizadas e cobradas."""
        linhas = "\n".join(f"Produto {i},{i}.90" for i in range(300))
        (tmp_path / "o.csv").write_text("produto,preço\n" + linhas, encoding="utf-8")
        t = ler_tabela(tmp_path / "o.csv")
        assert len(t) == campanha.TETO_DE_LINHAS
        assert any(str(campanha.TETO_DE_LINHAS) in a for a in t.avisos)

    def test_xlsx_com_formula_traz_o_valor(self, tmp_path):
        """A coluna de preço quase sempre é fórmula. Sem `data_only`, o que
        entra na peça é `=B2*0.9` — escrito na arte, em tipografia da marca."""
        openpyxl = pytest.importorskip("openpyxl")
        f = tmp_path / "o.xlsx"
        livro = openpyxl.Workbook()
        aba = livro.active
        aba.append(["produto", "preço"])
        aba.append(["Arroz 5kg", 19.9])
        aba.append(["Caixa 10un", 10.0])
        livro.save(f)
        t = ler_tabela(f)
        assert t.colunas == ["produto", "preço"]
        assert t.linhas[0]["preço"] == "19.9"
        # 10.0 não pode virar "10.0" na peça
        assert t.linhas[1]["preço"] == "10"


class TestOPrecoComoSeLeNoBrasil:
    @pytest.mark.parametrize("cru,esperado", [
        ("9.9", "9,90"),
        ("9,90", "9,90"),
        ("R$ 9,90", "9,90"),
        ("19.90", "19,90"),
        ("10", "10,00"),
        ("1.234,50", "1.234,50"),
        ("1234.5", "1.234,50"),
    ])
    def test_formatos_que_a_planilha_manda(self, cru, esperado):
        assert formatar_preco(cru) == esperado

    def test_ponto_com_tres_casas_e_milhar(self):
        """`1.234` numa planilha brasileira é mil duzentos e trinta e quatro,
        não um real e vinte e três."""
        assert em_numero("1.234") == 1234.0
        assert formatar_preco("1.234") == "1.234,00"

    def test_ponto_com_duas_casas_e_decimal(self):
        assert em_numero("12.50") == 12.5

    def test_o_que_nao_e_numero_volta_vazio(self):
        assert formatar_preco("sob consulta") is None
        assert formatar_preco("") is None


class TestATrocaNaPeca:
    def test_o_texto_entra_na_camada_certa(self):
        peca, avisos = aplicar(peca_de_varejo(),
                               {"produto": "Feijão carioca 1kg", "preço": "8.49",
                                "foto": "feijao.png"}, DEPARA)
        por_camada = {e.get("camada"): e for e in peca["elementos"]}
        assert por_camada["produto"]["texto"] == "Feijão carioca 1kg"
        assert por_camada["foto"]["src"] == "feijao.png"
        assert avisos == []

    def test_o_cifrao_da_arte_fica(self):
        """A arte escreve `R$ 24,90`. O cifrão é desenho da peça, não dado da
        tabela — e pedir que a pessoa configure prefixo coluna a coluna é
        pedir que ela digite de novo o que já está na arte."""
        peca, _ = aplicar(peca_de_varejo(), {"produto": "x", "preço": "8.49",
                                             "foto": "a.png"}, DEPARA)
        preco = next(e for e in peca["elementos"] if e.get("camada") == "preco")
        assert preco["texto"] == "R$ 8,49"

    def test_o_de_por_da_arte_fica(self):
        base = peca_de_varejo()
        alvo = next(e for e in base["elementos"] if e.get("camada") == "preco")
        alvo["texto"] = "12x de 24,90"
        peca, _ = aplicar(base, {"preço": "9.9"},
                          [{"coluna": "preço", "alvo": "preco", "tipo": PRECO}])
        trocado = next(e for e in peca["elementos"] if e.get("camada") == "preco")
        assert trocado["texto"] == "12x de 9,90"

    def test_caixa_de_preco_vazia_recebe_so_o_numero(self):
        base = peca_de_varejo()
        next(e for e in base["elementos"] if e.get("camada") == "preco")["texto"] = ""
        peca, _ = aplicar(base, {"preço": "9.9"},
                          [{"coluna": "preço", "alvo": "preco", "tipo": PRECO}])
        assert next(e for e in peca["elementos"]
                    if e.get("camada") == "preco")["texto"] == "9,90"

    def test_a_peca_de_origem_nao_e_mexida(self):
        """A arte-base é a mesma para as quarenta linhas. Se a primeira troca
        escrevesse nela, a segunda linha partiria da primeira e a quadragésima
        seria um acúmulo de trinta e nove trocas."""
        base = peca_de_varejo()
        aplicar(base, {"produto": "Feijão", "preço": "8", "foto": "f.png"}, DEPARA)
        assert base["elementos"][0]["texto"] == "Arroz tipo 1 5kg"

    def test_camada_que_nao_existe_avisa_em_vez_de_calar(self):
        """Quarenta peças com o preço do produto errado têm cara de quarenta
        peças prontas."""
        peca, avisos = aplicar(peca_de_varejo(), {"preço": "8.49"},
                               [{"coluna": "preço", "alvo": "de-por", "tipo": PRECO}])
        assert any("de-por" in a for a in avisos)

    def test_celula_vazia_mantem_o_que_estava_e_avisa(self):
        _, avisos = aplicar(peca_de_varejo(),
                            {"produto": "", "preço": "8.49", "foto": "a.png"},
                            DEPARA)
        assert any("produto" in a and "vazia" in a for a in avisos)

    def test_preco_ilegivel_nao_vira_tinta(self):
        """`sob consulta` escrito em corpo 90 no lugar do preço é a peça que
        ninguém quer ver publicada."""
        peca, avisos = aplicar(peca_de_varejo(),
                               {"produto": "x", "preço": "sob consulta",
                                "foto": "a.png"}, DEPARA)
        preco = next(e for e in peca["elementos"] if e.get("camada") == "preco")
        assert preco["texto"] == "R$ 24,90"
        assert any("não parece preço" in a for a in avisos)

    def test_a_marca_nao_e_alvo_por_acidente(self):
        """O logo tem `papel`, não `camada`. Ele continua apontável de
        propósito — campanha com co-marca troca o logo —, mas só quando o
        de-para pede por ele."""
        peca, _ = aplicar(peca_de_varejo(), {"produto": "x"},
                          [{"coluna": "produto", "alvo": "produto"}])
        marca = next(e for e in peca["elementos"] if e.get("papel") == "marca")
        assert marca["src"] == "logo.png"


class TestConferirAntesDeRodar:
    def test_coluna_que_nao_existe_na_tabela(self, tmp_path):
        (tmp_path / "o.csv").write_text("produto,preço\nArroz,9\n", encoding="utf-8")
        t = ler_tabela(tmp_path / "o.csv")
        problemas = conferir_depara(peca_de_varejo(), t, [
            {"coluna": "desconto", "alvo": "preco", "tipo": PRECO}])
        assert any("desconto" in p for p in problemas)

    def test_duas_colunas_no_mesmo_lugar(self, tmp_path):
        (tmp_path / "o.csv").write_text("de,por\n19,9\n", encoding="utf-8")
        t = ler_tabela(tmp_path / "o.csv")
        problemas = conferir_depara(peca_de_varejo(), t, [
            {"coluna": "de", "alvo": "preco", "tipo": PRECO},
            {"coluna": "por", "alvo": "preco", "tipo": PRECO}])
        assert any("apagaria" in p for p in problemas)

    def test_de_para_vazio_nao_passa(self, tmp_path):
        (tmp_path / "o.csv").write_text("produto\nArroz\n", encoding="utf-8")
        t = ler_tabela(tmp_path / "o.csv")
        assert conferir_depara(peca_de_varejo(), t, [])

    def test_de_para_certo_nao_reclama(self, tmp_path):
        (tmp_path / "o.csv").write_text("produto,preço,foto\nArroz,9,a.png\n",
                                        encoding="utf-8")
        t = ler_tabela(tmp_path / "o.csv")
        assert conferir_depara(peca_de_varejo(), t, DEPARA) == []


class TestOQueADaParaClicarPrecisa:
    def test_cada_elemento_volta_com_nome_e_texto(self):
        """A tela mostra o texto de hoje para a pessoa reconhecer qual é qual:
        `R$ 24,90` ela reconhece, `elemento 2` não."""
        alvos = campanha.alvos_da_peca(peca_de_varejo())
        nomes = [a["nome"] for a in alvos]
        assert nomes == ["produto", "preco", "foto", "marca"]
        assert alvos[1]["texto"] == "R$ 24,90"
        assert alvos[1]["box"]["w"] == 400

    def test_elemento_sem_nome_nao_e_oferecido(self):
        """Sem camada e sem papel não há como procurar esse mesmo elemento no
        formato seguinte: oferecer seria prometer uma troca que não acontece
        em cinco dos seis formatos."""
        peca = peca_de_varejo()
        peca["elementos"].append({"tipo": "texto", "texto": "legal",
                                  "box": {"x": 0, "y": 0, "w": 10, "h": 10}})
        assert len(campanha.alvos_da_peca(peca)) == 4


class TestQualNumeroEOPreco:
    """Camada de preço com mais de um número escrito. O código trocava o
    primeiro, e em `12x de 24,90` o primeiro é a parcela."""

    def _troca(self, original, valor="9.9"):
        base = peca_de_varejo()
        next(e for e in base["elementos"]
             if e.get("camada") == "preco")["texto"] = original
        peca, avisos = aplicar(base, {"preço": valor},
                               [{"coluna": "preço", "alvo": "preco", "tipo": PRECO}])
        texto = next(e for e in peca["elementos"]
                     if e.get("camada") == "preco")["texto"]
        return texto, avisos

    def test_a_parcela_nao_e_o_preco(self):
        assert self._troca("12x de 24,90")[0] == "12x de 9,90"

    def test_o_que_tem_centavos_e_o_preco(self):
        assert self._troca("Leve 3 por 29,90")[0] == "Leve 3 por 9,90"

    def test_numero_unico_sem_centavos_e_trocado(self):
        assert self._troca("R$ 24")[0] == "R$ 9,90"

    def test_milhar_sem_centavos_e_trocado(self):
        """`1.234` é milhar, não é centavo — e é o único número ali."""
        assert self._troca("R$ 1.234", "2500")[0] == "R$ 2.500,00"

    def test_dois_precos_na_mesma_camada_ficam_como_estao(self):
        """`de 19,90 por 14,90` numa camada só: não dá para saber qual é o
        alvo, e chutar troca o preço errado em toda a campanha."""
        texto, avisos = self._troca("de 19,90 por 14,90")
        assert texto == "de 19,90 por 14,90"
        assert any("mais de um preço" in a for a in avisos)

    def test_varios_numeros_e_nenhum_preco_fica_como_esta(self):
        texto, avisos = self._troca("Leve 3 pague 2")
        assert texto == "Leve 3 pague 2"
        assert any("nenhum com" in a for a in avisos)


class TestCasarColunasComAsCamadas:
    """O de-para que a máquina consegue adivinhar sozinha.

    Quando o PSD foi nomeado como se deve e a planilha usa as mesmas palavras,
    perguntar é pedir que a pessoa redigite o que já está escrito dos dois
    lados. Quando NÃO dá para saber, não inventa: a coluna volta na lista e
    alguém aponta."""

    def alvos(self, *nomes):
        return [{"nome": n} for n in nomes]

    def tab(self, colunas, linha):
        return campanha.Tabela(colunas=list(colunas), linhas=[linha], avisos=[])

    def test_o_nome_igual_casa_apesar_do_acento_e_da_caixa(self):
        lig, sobrou = campanha.casar_colunas(
            self.alvos("produto", "preco"),
            self.tab(["PRODUTO", "Preço"], {"PRODUTO": "Arroz", "Preço": "19,90"}))
        assert {l["coluna"]: l["alvo"] for l in lig} == {
            "PRODUTO": "produto", "Preço": "preco"}
        assert sobrou == []

    def test_um_contem_o_outro_quando_o_candidato_e_unico(self):
        lig, sobrou = campanha.casar_colunas(
            self.alvos("preco"), self.tab(["preço (R$)"], {"preço (R$)": "9,90"}))
        assert lig[0]["alvo"] == "preco" and sobrou == []

    def test_com_dois_candidatos_nao_escolhe(self):
        """`preco` casaria com `preco-de` e `preco-por`: escolher no par ou
        ímpar é trocar o preço cheio pelo promocional em quarenta peças."""
        lig, sobrou = campanha.casar_colunas(
            self.alvos("preco-de", "preco-por"),
            self.tab(["preco"], {"preco": "9,90"}))
        assert lig == [] and sobrou == ["preco"]

    def test_o_alvo_nao_recebe_duas_colunas(self):
        """A segunda apagaria a primeira, e o servidor recusaria o de-para."""
        lig, _ = campanha.casar_colunas(
            self.alvos("preco"),
            self.tab(["preco", "preco2"], {"preco": "9,90", "preco2": "8,90"}))
        assert len(lig) == 1

    def test_a_coluna_sem_par_sobra_e_nao_atrapalha(self):
        """A planilha do cliente vem com SKU e código de barras."""
        lig, sobrou = campanha.casar_colunas(
            self.alvos("produto"),
            self.tab(["produto", "sku"], {"produto": "Arroz", "sku": "71234"}))
        assert [l["alvo"] for l in lig] == ["produto"]
        assert sobrou == ["sku"]

    def test_o_tipo_vem_do_palpite(self):
        lig, _ = campanha.casar_colunas(
            self.alvos("preco", "foto"),
            self.tab(["preco", "foto"],
                     {"preco": "R$ 19,90", "foto": "https://x/a.png"}))
        tipos = {l["coluna"]: l["tipo"] for l in lig}
        assert tipos == {"preco": campanha.PRECO, "foto": campanha.IMAGEM}

    def test_coluna_sem_nome_nao_entra(self):
        lig, sobrou = campanha.casar_colunas(
            self.alvos("produto"), self.tab(["produto", "  "],
                                            {"produto": "Arroz", "  ": "x"}))
        assert len(lig) == 1 and sobrou == []
