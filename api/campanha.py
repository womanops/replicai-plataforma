"""A campanha de varejo: uma arte-base, uma tabela, muitas peças.

Varejo não é uma peça por produto desenhada do zero. É a MESMA peça com o
produto, o preço e a oferta trocados — e a tabela com esses valores a agência
já tem na mão, porque veio do cliente. Fazer a campanha entrar por ela é tirar
do caminho a digitação de quarenta preços, que é onde o erro mora.

Aqui mora só a leitura da tabela e a troca dos valores. Quem compõe, quem mede
e quem desenha continua sendo o de sempre: depois que os valores entraram, uma
variação é uma peça como qualquer outra, e passa pelas mesmas réguas.

O ALVO DA TROCA É O NOME DA CAMADA, não a posição do elemento. Cada formato
remonta a peça do seu jeito e a ordem dos elementos muda entre eles; a camada
que veio do PSD é a mesma nos seis. Amarrar por posição funcionaria na peça em
que o de-para foi feito e trocaria o preço pelo nome do produto na seguinte.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# Tipos de campo. O tipo não é enfeite: ele decide o que acontece com o valor
# cru da planilha antes de ele virar tinta.
TEXTO = "texto"        # entra como está
PRECO = "preco"        # 9.9 vira 9,90 — e só o número muda, ver `_trocar_numero`
IMAGEM = "imagem"      # o valor é um link/arquivo; quem baixa é outro
TIPOS = (TEXTO, PRECO, IMAGEM)

# Teto de linhas por campanha. Não é limite de produto: é limite de engano.
# Uma planilha de catálogo inteiro tem milhares de linhas, e mandar isso para a
# esteira sem querer são milhares de peças renderizadas e cobradas. Quem tem
# mais do que isso divide em campanhas, e sabe que está dividindo.
TETO_DE_LINHAS = 200


@dataclass
class Tabela:
    colunas: list[str]
    linhas: list[dict]
    avisos: list[str] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.linhas)


def _limpar_cabecalho(nome: str) -> str:
    """O cabeçalho é o que a pessoa vê na tela do de-para, então ele chega
    como foi escrito — só sem o espaço de sobra e sem a célula vazia."""
    return re.sub(r"\s+", " ", str(nome or "")).strip()


def _ler_csv(bruto: bytes) -> tuple[list[str], list[list[str]]]:
    """CSV de planilha brasileira vem de três jeitos e os três têm que entrar.

    Separador: o Excel em português grava com ponto e vírgula, o Google Sheets
    com vírgula. Acentuação: UTF-8 quase sempre, mas o Excel antigo ainda grava
    em Latin-1, e nesse caso ler como UTF-8 levanta no primeiro "Ã§". O BOM do
    Excel entra como caractere invisível no PRIMEIRO cabeçalho, e aí a coluna
    "produto" não casa com nada e ninguém vê por quê.
    """
    try:
        texto = bruto.decode("utf-8-sig")        # -sig come o BOM do Excel
    except UnicodeDecodeError:
        texto = bruto.decode("latin-1")
    amostra = texto[:4096]
    try:
        dialeto = csv.Sniffer().sniff(amostra, delimiters=",;\t")
    except csv.Error:
        # uma coluna só, ou separador que o farejador não reconheceu: vírgula
        # é o padrão e o de-para mostra na tela o que foi entendido
        dialeto = csv.excel
    linhas = list(csv.reader(io.StringIO(texto), dialeto))
    if not linhas:
        return [], []
    return linhas[0], linhas[1:]


def _ler_xlsx(caminho: Path) -> tuple[list[str], list[list]]:
    from openpyxl import load_workbook

    # data_only: a célula de preço costuma ser fórmula, e sem isto vem
    # "=B2*0.9" em vez de 9,90 — e isso viraria tinta na peça
    livro = load_workbook(caminho, read_only=True, data_only=True)
    aba = livro.active
    linhas = [list(l) for l in aba.iter_rows(values_only=True)]
    livro.close()
    if not linhas:
        return [], []
    return linhas[0], linhas[1:]


def ler_tabela(caminho: Path | str) -> Tabela:
    """A planilha vira cabeçalho + linhas, do jeito que a pessoa salvou.

    Devolve os avisos junto em vez de levantar: tabela de cliente vem com
    linha em branco no fim, coluna sem nome no canto e uma linha de total lá
    embaixo. Nada disso é motivo para recusar a campanha inteira — é motivo
    para dizer o que foi ignorado, e deixar quem assina conferir.
    """
    caminho = Path(caminho)
    avisos: list[str] = []
    if caminho.suffix.lower() in {".xlsx", ".xlsm"}:
        cab, corpo = _ler_xlsx(caminho)
    else:
        cab, corpo = _ler_csv(caminho.read_bytes())

    colunas = [_limpar_cabecalho(c) for c in cab]
    # coluna sem nome não dá para apontar no de-para: fica de fora, e o aviso
    # diz quantas, porque "sumiu uma coluna" é reclamação garantida
    anonimas = sum(1 for c in colunas if not c)
    if anonimas:
        avisos.append(f"{anonimas} coluna(s) sem nome no cabeçalho ficaram de fora")
    repetidas = {c for c in colunas if c and colunas.count(c) > 1}
    if repetidas:
        avisos.append("coluna repetida no cabeçalho, e só a primeira vale: "
                      + ", ".join(sorted(repetidas)))

    vistas: set[str] = set()
    uteis: list[tuple[int, str]] = []
    for i, c in enumerate(colunas):
        if c and c not in vistas:
            vistas.add(c)
            uteis.append((i, c))

    linhas: list[dict] = []
    vazias = 0
    for bruta in corpo:
        linha = {nome: _celula(bruta[i] if i < len(bruta) else "")
                 for i, nome in uteis}
        if not any(v for v in linha.values()):
            vazias += 1
            continue
        linhas.append(linha)
    if vazias:
        avisos.append(f"{vazias} linha(s) em branco ignorada(s)")
    if len(linhas) > TETO_DE_LINHAS:
        avisos.append(f"a tabela tem {len(linhas)} linhas e eu trabalho com "
                      f"{TETO_DE_LINHAS} por campanha: as de baixo ficaram de "
                      f"fora. Divida em campanhas menores")
        linhas = linhas[:TETO_DE_LINHAS]

    return Tabela(colunas=[c for _, c in uteis], linhas=linhas, avisos=avisos)


def _celula(v) -> str:
    """O valor da célula como texto, sem o rabo que o Excel põe nos números.

    O xlsx devolve o preço como float, e `str(9.9)` é "9.9" — mas `str(10.0)`
    é "10.0", e esse ".0" vira tinta na peça se ninguém tirar.
    """
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


# --- preço ------------------------------------------------------------------

_NUMERO = re.compile(r"\d[\d.,]*")


def em_numero(valor: str) -> float | None:
    """O número que está escrito aí, lido como quem lê preço no Brasil.

    A regra do ponto é a única parte ambígua, e ela é decidida assim: se há
    vírgula, a vírgula é o decimal e o ponto é milhar — "1.234,50". Sem
    vírgula, ponto com TRÊS casas depois é milhar ("1.234" é mil duzentos) e
    ponto com uma ou duas casas é decimal ("12.5" é doze e cinquenta). É a
    leitura que acerta a planilha de varejo; quem exporta em formato americano
    com milhar vai ver o preço errado na prévia, que é para isso que ela serve.
    """
    achado = _NUMERO.search(str(valor or ""))
    if not achado:
        return None
    t = achado.group(0).rstrip(".,")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") == 1:
        inteiro, _, casas = t.partition(".")
        if len(casas) == 3:
            t = inteiro + casas          # milhar
    elif t.count(".") > 1:
        t = t.replace(".", "")           # 1.234.567
    try:
        return float(t)
    except ValueError:
        return None


def formatar_preco(valor: str) -> str | None:
    """9.9 vira "9,90". Sem símbolo e sem prefixo de propósito: o que vem
    antes e depois do número já está desenhado na arte, e é de lá que sai —
    ver `_trocar_numero`."""
    n = em_numero(valor)
    if n is None:
        return None
    inteiro, centavos = divmod(round(abs(n) * 100), 100)
    corpo = f"{inteiro:,}".replace(",", ".")
    return f"{'-' if n < 0 else ''}{corpo},{centavos:02d}"


def _tem_centavos(t: str) -> bool:
    """Esse número está escrito como preço, com centavos no fim?

    `24,90` sim. `12` não. `1.234` também não: ponto com três casas é milhar,
    pela mesma leitura de `em_numero`.
    """
    return bool(re.search(r"[.,]\d{1,2}$", t))


def _trocar_numero(original: str, novo: str) -> tuple[str, str | None]:
    """Troca só o número e preserva o que estava em volta dele.

    A arte escreve "R$ 12,90", "12x de 9,90", "por apenas 9,90". O cifrão, o
    "x", o "de" e o "por apenas" são desenho da peça, não dado da planilha — e
    pedir que a pessoa configure prefixo e sufixo coluna a coluna é pedir que
    ela digite de novo o que já está na arte.

    QUAL número é o preço, quando há mais de um: o que tem centavos. Em
    "12x de 24,90" o primeiro número é a parcela, e trocar o primeiro — que é
    o que o código fazia — entregava "9,90x de 24,90" em quarenta peças.
    Quando há dois com centavos ("de 19,90 por 14,90" numa camada só), não há
    como saber qual é, e aí a régua não decide: devolve o original e o motivo.

    Sem número no original (uma caixa de preço vazia), entra o valor sozinho.
    """
    achados = [m for m in _NUMERO.finditer(original or "")]
    if not achados:
        return novo, None
    com_centavos = [m for m in achados if _tem_centavos(m.group(0).rstrip(".,"))]
    if len(com_centavos) > 1:
        return original, ("esta camada tem mais de um preço escrito "
                          f"(`{original}`): não dá para saber qual trocar, "
                          "então ela ficou como estava")
    alvo = com_centavos[0] if com_centavos else (achados[0] if len(achados) == 1 else None)
    if alvo is None:
        return original, ("esta camada tem mais de um número e nenhum com "
                          f"centavos (`{original}`): ficou como estava")
    return original[:alvo.start()] + novo + original[alvo.end():], None


# --- a troca na peça --------------------------------------------------------

def alvos_da_peca(peca: dict) -> list[dict]:
    """O que dá para apontar nesta peça, na ordem em que está desenhado.

    É isto que a tela do de-para mostra para a pessoa clicar: cada elemento com
    o nome pelo qual ele vai ser procurado nos OUTROS formatos, e o texto que
    está nele hoje, que é como ela reconhece qual é qual.
    """
    achados = []
    for i, e in enumerate(peca.get("elementos") or []):
        nome = e.get("camada") or e.get("papel")
        if not nome:
            continue
        achados.append({"nome": nome, "i": i, "tipo": e.get("tipo"),
                        "texto": e.get("texto") or "",
                        "box": e.get("box") or {}})
    return achados


def _casa(elemento: dict, nome: str) -> bool:
    return (elemento.get("camada") or elemento.get("papel") or "") == nome


def aplicar(peca: dict, linha: dict, depara: list[dict]) -> tuple[dict, list[str]]:
    """A peça desta linha da tabela. Devolve (peça nova, avisos).

    Não desenha e não baixa nada: troca valor. A imagem entra pelo nome do
    arquivo que já foi resolvido antes — manter a rede fora daqui é o que
    permite conferir a campanha inteira sem gastar um byte.

    Cada aviso daqui é uma linha do painel de conferência. Ficar calado quando
    uma coluna não encontrou lugar na peça entregaria quarenta peças com o
    preço do produto errado — todas com cara de peça pronta.
    """
    nova = {**peca, "elementos": [dict(e) for e in (peca.get("elementos") or [])]}
    avisos: list[str] = []

    for liga in depara:
        coluna = liga.get("coluna")
        nome = liga.get("alvo")
        tipo = liga.get("tipo") or TEXTO
        if not coluna or not nome:
            continue
        if coluna not in linha:
            avisos.append(f"a tabela não tem a coluna `{coluna}`")
            continue
        crus = linha.get(coluna, "")
        onde = [e for e in nova["elementos"] if _casa(e, nome)]
        if not onde:
            avisos.append(f"`{nome}` não existe nesta peça: a coluna "
                          f"`{coluna}` não entrou")
            continue
        if not str(crus).strip():
            avisos.append(f"`{coluna}` está vazia nesta linha: "
                          f"`{nome}` ficou como estava")
            continue

        for e in onde:
            if tipo == IMAGEM:
                e["src"] = str(crus)
                e["tipo"] = "imagem"
            elif tipo == PRECO:
                formatado = formatar_preco(crus)
                if formatado is None:
                    avisos.append(f"`{coluna}` não parece preço nesta linha "
                                  f"(`{crus}`): `{nome}` ficou como estava")
                    continue
                texto, porque = _trocar_numero(e.get("texto") or "", formatado)
                if porque:
                    avisos.append(f"`{nome}`: {porque}")
                e["texto"] = texto
            else:
                e["texto"] = str(crus)

    return nova, avisos


def conferir_depara(peca: dict, tabela: Tabela, depara: list[dict]) -> list[str]:
    """O que está torto no de-para, ANTES de rodar a campanha.

    Rodar quarenta linhas para descobrir que a coluna do preço apontava para o
    nome do produto custa o render das quarenta. Aqui custa nada.
    """
    problemas: list[str] = []
    nomes = {a["nome"] for a in alvos_da_peca(peca)}
    usados: set[str] = set()
    for liga in depara:
        coluna, nome = liga.get("coluna"), liga.get("alvo")
        if not coluna or not nome:
            problemas.append("há uma ligação sem coluna ou sem alvo")
            continue
        if liga.get("tipo") and liga["tipo"] not in TIPOS:
            problemas.append(f"tipo desconhecido em `{coluna}`: {liga['tipo']}")
        if coluna not in tabela.colunas:
            problemas.append(f"a tabela não tem a coluna `{coluna}`")
        if nome not in nomes:
            problemas.append(f"a peça não tem `{nome}`")
        if nome in usados:
            problemas.append(f"duas colunas apontam para `{nome}`: "
                             f"a de baixo apagaria a de cima")
        usados.add(nome)
    if not depara:
        problemas.append("nenhuma coluna foi ligada à peça")
    return problemas


# --- o endereço da peça de uma variação --------------------------------------

# Entre a variação e o formato. Dois traços porque os ids de formato usam um
# só — `ig-feed-1x1`, `gdn-728x90` — e aí dá para voltar do nome do arquivo
# para as duas partes sem ambiguidade.
SEPARADOR = "--"

_ID = re.compile(r"^(?:v(\d{1,3})--)?([a-z0-9][a-z0-9-]{1,63})$")


def id_da_peca(formato: str, linha: int | None = None) -> str:
    """O nome da peça desta variação neste formato.

    A variação vai NA FRENTE para a pasta e o zip saírem agrupados por
    produto: quem confere a campanha abre o Arroz inteiro, não todos os
    Stories da campanha. E a peça de uma campanha continua sendo um arquivo em
    `pecas/`, como qualquer outra — é isso que faz o ajuste à mão, o refazer, a
    animação e a exportação funcionarem numa variação sem mudar nada neles.
    """
    if linha is None:
        return formato
    return f"v{int(linha):02d}{SEPARADOR}{formato}"


def partes_do_id(peca_id: str) -> tuple[str, int | None]:
    """(formato, linha) do nome da peça. Levanta se não for um id válido.

    É por aqui que o nome vindo da URL vira caminho em disco, então ele é
    conferido inteiro contra o catálogo de formatos: identificador que não
    casa com formato conhecido não chega a virar arquivo.
    """
    from motor.replica import formato_by_id

    achado = _ID.match(str(peca_id or ""))
    if not achado:
        raise ValueError(f"identificador de peça inválido: {peca_id}")
    linha, formato = achado.group(1), achado.group(2)
    if not formato_by_id(formato):
        raise ValueError(f"formato desconhecido: {formato}")
    return formato, (int(linha) if linha is not None else None)


def rotulo_da_linha(linha: dict, depara: list[dict]) -> str:
    """Como esta variação aparece no painel de conferência.

    O primeiro campo de texto do de-para, que em varejo é o nome do produto:
    "Arroz tipo 1 5kg" ela reconhece, "variação 7" não. Sem campo de texto,
    o primeiro valor que houver — nunca o número da linha sozinho.
    """
    for liga in depara:
        if (liga.get("tipo") or TEXTO) == TEXTO:
            v = str(linha.get(liga.get("coluna"), "")).strip()
            if v:
                return v[:60]
    for v in linha.values():
        if str(v).strip():
            return str(v).strip()[:60]
    return ""


# --- o palpite de tipo -------------------------------------------------------

def _chave(nome: str) -> str:
    """O nome sem o que atrapalha comparar: acento, caixa, espaço, pontuação.

    `Preço`, `preco`, `PREÇO ` e `preço (R$)` são a mesma intenção escrita por
    pessoas diferentes: a planilha vem do cliente e a camada vem do designer,
    e nunca combinaram a grafia entre si.
    """
    sem = unicodedata.normalize("NFKD", str(nome or ""))
    sem = "".join(c for c in sem if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", sem.lower())


def casar_colunas(alvos: list[dict], tabela: "Tabela") -> tuple[list[dict], list[str]]:
    """O de-para que dá para adivinhar sozinho, e as colunas que sobraram.

    Devolve `(ligações, colunas sem lugar)`. Quando o PSD foi nomeado como se
    deve — uma camada `produto`, uma `preco`, uma `foto` — e a planilha usa as
    mesmas palavras, não há nada que perguntar: perguntar aqui seria pedir que
    a pessoa redigite o que já está escrito nos dois lados.

    O que NÃO acontece aqui é adivinhar no escuro. Só casa nome com nome: o
    exato, e depois o que contém o outro quando há um único candidato. Coluna
    que não casou volta na lista e vai ser apontada à mão: trocar o preço pelo
    nome do produto em quarenta peças por um palpite calado é o erro que esta
    função existe para não cometer, e o alvo errado tem a mesma cara de peça
    pronta que o certo.
    """
    livres = {a["nome"]: _chave(a["nome"]) for a in alvos}
    ligacoes: list[dict] = []
    sobraram: list[str] = []

    def amostra(col: str) -> list[str]:
        return [str(l.get(col, "")) for l in tabela.linhas[:20]]

    def ligar(col: str, nome: str) -> None:
        ligacoes.append({"coluna": col, "alvo": nome,
                         "tipo": palpite_de_tipo(col, amostra(col))})
        livres.pop(nome, None)

    pendentes = [c for c in tabela.colunas if str(c).strip()]

    # 1) o nome igual ao nome
    restam = []
    for col in pendentes:
        igual = [n for n, k in livres.items() if k == _chave(col)]
        if len(igual) == 1:
            ligar(col, igual[0])
        else:
            restam.append(col)

    # 2) um contém o outro, e só se houver um único candidato: `preço (R$)` na
    #    camada `preco` é a mesma coisa; com duas camadas candidatas, não é
    for col in restam:
        k = _chave(col)
        perto = [n for n, c in livres.items() if k and c and (k in c or c in k)]
        if len(perto) == 1:
            ligar(col, perto[0])
        else:
            sobraram.append(col)

    return ligacoes, sobraram


def palpite_de_tipo(coluna: str, amostra: list[str]) -> str:
    """O tipo que esta coluna PARECE ter, pelo nome e pelo conteúdo.

    Palpite e não decisão: chega marcado na tela e quem assina confirma. A
    régua mede, não decide — e trocar o preço pelo nome do produto em quarenta
    peças por causa de um palpite calado é exatamente o que não pode acontecer.
    """
    nome = (coluna or "").strip().lower()
    valores = [str(v).strip() for v in amostra if str(v).strip()]

    if any(re.match(r"https?://", v) for v in valores):
        return IMAGEM
    if any(p in nome for p in ("foto", "imagem", "asset", "arte", "link", "url")):
        return IMAGEM
    if any(v.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) for v in valores):
        return IMAGEM

    if any(p in nome for p in ("preç", "prec", "valor", "r$", "de ", "por")):
        if valores and sum(1 for v in valores if em_numero(v) is not None) >= len(valores) / 2:
            return PRECO
    # sem pista no nome, o conteúdo decide: a maioria com cara de dinheiro
    com_dinheiro = sum(1 for v in valores
                       if re.search(r"(R\$|\d[.,]\d{2}\b)", v) and em_numero(v) is not None)
    if valores and com_dinheiro >= len(valores) / 2:
        return PRECO
    return TEXTO


# --- o texto que não coube ---------------------------------------------------

def o_que_nao_coube(pasta: Path, peca_id: str, peca: dict) -> list[str]:
    """Que textos estouraram a caixa nesta peça, pelo relatório do render.

    É o defeito número um da campanha por planilha, e ele não aparece na
    linha: "Arroz 5kg" e "Detergente líquido concentrado neutro 500ml" entram
    na mesma caixa, e só o segundo invade o preço. Quem vê é o navegador, na
    hora de desenhar — e o relatório já dizia, era a campanha que não lia.

    Volta o NOME DA CAMADA, não o índice: é por ele que a pessoa reconhece o
    que precisa olhar, e é o mesmo nome do de-para que ela acabou de montar.
    """
    import json

    arq = Path(pasta) / "pecas" / f"{peca_id}.report.json"
    if not arq.exists():
        return []
    try:
        rel = json.loads(arq.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    elementos = peca.get("elementos") or []
    apertados = []
    for i, e in enumerate(rel.get("elementos") or []):
        if str(e.get("overflow") or "0") != "1" or i >= len(elementos):
            continue
        dono = elementos[i]
        nome = dono.get("camada") or dono.get("papel") or f"elemento {i + 1}"
        if nome not in apertados:
            apertados.append(nome)
    return apertados
