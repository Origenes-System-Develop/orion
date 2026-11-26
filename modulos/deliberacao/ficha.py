"""Preenche a Ficha de Deliberação (xlsx) com os dados do boletim da SED.

Como funciona
-------------
* O modelo (ficha/modelo.xlsx) NUNCA é alterado. Cada ficha é montada na memória
  a partir dele (nada é gravado em disco) e entregue como download.
* Preenche: nome, situação, nº de chamada, ano/turma, ano letivo, a lista de
  matérias e, para cada matéria, nota (C) e faltas (F) de cada bimestre e do
  Final.
* Se houver mais matérias do que linhas na lista, tudo o que está abaixo dela
  (itinerário formativo, total, ocorrências, imagens...) é empurrado para baixo.
* Bimestre sem lançamento na SED fica em branco.
* Boletins com curso técnico ("Educação Profissional Técnico") ganham um bloco
  extra, copiado de ficha/curso.xlsx, entre as notas e as Ocorrências. O título
  vira o tipo de ensino e o nome da área vira o curso (ex.: Desenvolvimento de
  Sistemas). Cada bimestre da SED ocupa um par C/F dos semestres do bloco.
"""

import io
import json
import os
import re
import textwrap
import unicodedata
from copy import copy
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment, Border, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.cell_range import MultiCellRange
from openpyxl.worksheet.merge import MergedCellRange

BASE = Path(__file__).parent
MODELO = Path(os.getenv("FICHA_MODELO", BASE / "ficha" / "modelo.xlsx"))
CURSO = Path(os.getenv("FICHA_CURSO", BASE / "ficha" / "curso.xlsx"))
MAPEAMENTO = BASE / "mapeamento.json"


class ErroFicha(Exception):
    pass


# ------------------------------------------------------------
# Utilidades
# ------------------------------------------------------------

def norm(s) -> str:
    """'Ed. física' -> 'ed fisica' | 'N°:' -> 'n'"""
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# Palavras que a SED escreve sem acento (e em maiúsculas) -> forma correta
PALAVRAS = {
    "lingua": "Língua", "matematica": "Matemática", "historia": "História",
    "educacao": "Educação", "fisica": "Física", "quimica": "Química",
    "ingles": "Inglês", "redacao": "Redação", "orientacao": "Orientação",
    "robotica": "Robótica", "informatica": "Informática",
    "programacao": "Programação", "inteligencia": "Inteligência",
    "codigo": "Código", "tecnologia": "Tecnologia", "biologia": "Biologia",
    "geografia": "Geografia", "filosofia": "Filosofia", "sociologia": "Sociologia",
    "financeira": "Financeira", "aprofundamento": "Aprofundamento",
    "itinerario": "Itinerário", "formativo": "Formativo", "projeto": "Projeto",
    "ciencias": "Ciências", "natureza": "Natureza", "humanas": "Humanas",
    "linguagens": "Linguagens", "trabalho": "Trabalho",
    "inovacao": "Inovação", "comunicacao": "Comunicação", "producao": "Produção",
    "praticas": "Práticas", "pratica": "Prática", "musica": "Música",
    "tecnica": "Técnica", "tecnicas": "Técnicas", "tecnico": "Técnico",
    "religioso": "Religioso", "cultura": "Cultura", "estrangeira": "Estrangeira",
}
PEQUENAS = {"de", "da", "do", "das", "dos", "e", "em", "para", "com", "a", "o",
            "as", "os", "no", "na", "nos", "nas", "por", "ao"}


def carregar_nomes():
    """Nomes personalizados: mapeamento.json -> {"nomes": {"SED": "Como quer ver"}}"""
    if not MAPEAMENTO.exists():
        return {}
    try:
        dados = json.loads(MAPEAMENTO.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ErroFicha(f"mapeamento.json inválido: {e}")
    nomes = dados.get("nomes", {}) if isinstance(dados, dict) else {}
    return {norm(k): str(v) for k, v in nomes.items()
            if not str(k).startswith("_") and isinstance(v, str)}


def nome_exibicao(nome_sed: str, personalizados: dict) -> str:
    n = norm(nome_sed)
    if n in personalizados:
        return personalizados[n]
    nome = (nome_sed or "").strip()
    if any(c.islower() for c in nome):  # já veio com minúsculas: mantém
        return nome
    palavras = []
    for i, p in enumerate(nome.split()):
        baixo = p.lower()
        if baixo in PALAVRAS:
            palavras.append(PALAVRAS[baixo])
        elif i > 0 and baixo in PEQUENAS:
            palavras.append(baixo)
        else:  # 'FRONT-END' -> 'Front-End'
            palavras.append("-".join(x.capitalize() for x in baixo.split("-")))
    return " ".join(palavras)


def escrever(ws, coord, valor):
    """Escreve respeitando células mescladas (só a âncora aceita valor)."""
    cel = ws[coord]
    if isinstance(cel, MergedCell):
        for rng in ws.merged_cells.ranges:
            if coord in rng:
                cel = ws.cell(rng.min_row, rng.min_col)
                break
    cel.value = valor


def coluna_do_valor(ws, cel_rotulo):
    """Coluna onde fica o valor de um rótulo (depois do fim da mesclagem)."""
    col_fim = cel_rotulo.column
    for rng in ws.merged_cells.ranges:
        if cel_rotulo.coordinate in rng:
            col_fim = rng.max_col
            break
    return col_fim + 1


# ------------------------------------------------------------
# Localização das partes da ficha
# ------------------------------------------------------------

def achar_colunas(ws):
    """Acha a linha 'Bimestre' e devolve (linha, {1..4/'final': (col_nota, col_faltas)})."""
    for r in range(1, 15):
        if norm(ws.cell(r, 1).value) != "bimestre":
            continue
        colunas = {}
        for c in range(2, ws.max_column + 1):
            t = str(ws.cell(r, c).value or "").strip()
            m = re.match(r"^([1-4])\s*\.?\s*[ºo°]?\s*bim", t, re.I)
            if m:
                colunas[int(m.group(1))] = (c, c + 1)
            elif norm(t) == "final":
                colunas["final"] = (c, c + 1)
        if colunas:
            return r, colunas
    raise ErroFicha(f"Aba '{ws.title}': cabeçalho de bimestres não encontrado.")


def _tem_borda_inf(ws, r):
    for c in (1, 2):
        lado = ws.cell(r, c).border.bottom
        if lado is not None and lado.style:
            return True
    return False


def achar_bloco(ws, linha_cab):
    """(primeira, ultima) linha da lista de matérias.

    A lista vai da linha seguinte a 'Disciplinas' até antes do próximo bloco.
    O fim é achado, nesta ordem, por:
      1. um título na coluna A: Itinerário Formativo ou TOTAL
      2. o fim das linhas com borda inferior (a "tabela" desenhada no modelo)
    Uma linha vazia e sem borda inferior logo antes do próximo bloco é um
    espaçador e não conta como vaga.
    """
    primeira = linha_cab + 2
    marcadores = ("itinerario", "total")
    fim = None
    for r in range(primeira, ws.max_row + 1):
        n = norm(ws.cell(r, 1).value)
        if n and n.startswith(marcadores):
            fim = r
            break
    if fim is None:  # plano B: onde acabam as bordas da tabela
        r = primeira
        while r <= ws.max_row and _tem_borda_inf(ws, r):
            r += 1
        if r > primeira:
            fim = r
    if fim is None or fim <= primeira:
        achados = [f"A{r}={str(ws.cell(r, 1).value)[:20]!r}"
                   for r in range(primeira, primeira + 25) if ws.cell(r, 1).value]
        raise ErroFicha(
            f"Não achei o fim da lista de matérias na aba '{ws.title}' "
            f"(lista começa na linha {primeira}). Coluna A encontrada: "
            f"{', '.join(achados) or 'vazia'}.")
    sp = ws.cell(fim - 1, 1)
    espacador = fim - 1 > primeira and not sp.value and not _tem_borda_inf(ws, fim - 1)
    ultima = fim - 2 if espacador else fim - 1
    if ultima - primeira + 1 > 40:  # algo está errado: não escreve por cima do rodapé
        raise ErroFicha(
            f"A lista de matérias da aba '{ws.title}' parece ter "
            f"{ultima - primeira + 1} linhas (de {primeira} a {ultima}). "
            "Confira se o modelo tem o título 'Itinerário Formativo' ou 'TOTAL'.")
    return primeira, ultima


def escolher_aba(wb, aba, numero_chamada):
    if aba:
        for nome in wb.sheetnames:
            if norm(nome) == norm(aba):
                return wb[nome]
        raise ErroFicha(f"Aba '{aba}' não existe. Abas: {', '.join(wb.sheetnames)}")
    if len(wb.sheetnames) == 1:
        return wb.worksheets[0]
    if numero_chamada is not None:
        for tentativa in (str(numero_chamada).zfill(2), str(numero_chamada)):
            if tentativa in wb.sheetnames:
                return wb[tentativa]
    raise ErroFicha("O modelo tem várias abas: informe o nome da aba.")


# ------------------------------------------------------------
# Inserção de linhas (empurra tudo de baixo para baixo)
# ------------------------------------------------------------

def inserir_linhas(ws, linha, k, linha_modelo):
    """Insere k linhas em `linha`, deslocando conteúdo, mesclagens, alturas e imagens."""
    ate = ws.max_row
    alturas = {r: ws.row_dimensions[r].height for r in range(linha, ate + 1)}
    altura_modelo = ws.row_dimensions[linha_modelo].height
    mesclas = [r.coord for r in ws.merged_cells.ranges]

    ws.insert_rows(linha, k)  # move células (com estilo); não move o resto

    # mesclagens: as que começam abaixo descem; as que cruzam o ponto crescem
    ws.merged_cells = MultiCellRange()
    for coord in mesclas:
        mcr = MergedCellRange(ws, coord)
        if mcr.min_row >= linha:
            mcr.shift(row_shift=k)
        elif mcr.max_row >= linha:
            mcr.expand(down=k)
        ws.merged_cells.add(mcr)

    # alturas de linha
    for r, h in alturas.items():
        ws.row_dimensions[r + k].height = h
    for r in range(linha, linha + k):
        ws.row_dimensions[r].height = altura_modelo

    # imagens ancoradas abaixo do ponto
    for img in ws._images:
        a = img.anchor
        if getattr(a, "_from", None) is not None and a._from.row >= linha - 1:
            a._from.row += k
            if getattr(a, "to", None) is not None:
                a.to.row += k

    # linhas novas com o mesmo estilo (bordas, fonte) de uma linha de matéria
    for r in range(linha, linha + k):
        for c in range(1, ws.max_column + 1):
            ws.cell(r, c)._style = copy(ws.cell(linha_modelo, c)._style)


# ------------------------------------------------------------
# Preenchimento
# ------------------------------------------------------------

def _tamanho_nome(nome):
    """(tamanho_da_fonte, altura_da_linha) para o nome caber na coluna A."""
    candidatos = []
    for tam in (12, 10, 9, 8, 7):
        por_linha = max(5, int(153 / tam))  # ~caracteres por linha na coluna A
        linhas = len(textwrap.wrap(nome, width=por_linha)) or 1
        altura = max(15.75, linhas * tam * 1.25 + 3)
        candidatos.append((tam, altura))
    for tam, altura in candidatos:       # maior fonte que não passa de 2 linhas
        if altura <= 28.5:
            return tam, altura
    return candidatos[-1]


def _escrever_materia(ws, linha, colunas, materia, nome, resumo,
                      estilo_modelo=False, altura_min=0):
    cel = ws.cell(linha, 1)
    cel.value = nome
    tam, altura = _tamanho_nome(nome)
    if estilo_modelo:  # mantém negrito e centralização que o modelo definiu
        cel.font = Font(name=cel.font.name or "Arial", size=tam, bold=cel.font.b)
        cel.alignment = Alignment(horizontal=cel.alignment.horizontal or "center",
                                  vertical="center", wrap_text=True)
    else:
        cel.font = Font(name=cel.font.name or "Arial", size=tam)
        cel.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[linha].height = max(altura, altura_min)

    por_bim = {b["bimestre"]: b for b in materia.get("bimestres", [])}
    for chave, (col_c, col_f) in colunas.items():
        for col in (col_c, col_f):  # números centralizados na altura da linha
            c = ws.cell(linha, col)
            if estilo_modelo:
                # as células do curso.xlsx têm formatos misturados (até "R$"):
                # padroniza para número simples, centralizado
                c.number_format = "General"
                c.font = Font(name="Arial", size=10)
                c.alignment = Alignment(horizontal="center", vertical="center")
            else:
                c.alignment = Alignment(horizontal=c.alignment.horizontal or "center",
                                        vertical="center")
        dado = materia.get("final") if chave == "final" else por_bim.get(chave)
        if not dado or not dado.get("tem_dados"):
            continue  # sem lançamento: deixa em branco
        if dado.get("nota") is not None:
            ws.cell(linha, col_c).value = dado["nota"]
        if dado.get("faltas") is not None:
            ws.cell(linha, col_f).value = dado["faltas"]
        resumo["bimestres"].add(chave)


def _cabecalho(ws, dados, resumo):
    """Nome, situação, nº de chamada, ano/turma e ano letivo."""
    aluno = dados.get("aluno", {})
    turma = None
    if dados.get("serie"):
        n = re.match(r"\d+", dados["serie"])
        if n:
            turma = f"{n.group(0)}º" + (f" {dados['turma_letra']}" if dados.get("turma_letra") else "")
    alvos = {
        "nome": aluno.get("nome"),
        "situacao": dados.get("situacao"),
        "n": aluno.get("numero_chamada"),
        "ano turma": turma,
    }
    for r in range(1, 8):
        for c in range(1, ws.max_column + 1):
            cel = ws.cell(r, c)
            if isinstance(cel, MergedCell) or not isinstance(cel.value, str):
                continue
            chave = norm(cel.value)
            if chave in alvos and alvos[chave] not in (None, ""):
                destino = ws.cell(r, coluna_do_valor(ws, cel))
                escrever(ws, destino.coordinate, alvos[chave])
                resumo["cabecalho"].append(chave)

    # Ano letivo: 1ª linha do texto "2024\n\n Responsável: ..."
    ano = dados.get("ano_letivo")
    if ano:
        for c in range(1, ws.max_column + 1):
            cel = ws.cell(1, c)
            if isinstance(cel.value, str) and "responsável" in cel.value.lower():
                novo = re.sub(r"^\s*\d{4}", str(ano), cel.value, count=1)
                if novo != cel.value:
                    cel.value = novo
                    resumo["cabecalho"].append("ano letivo")


# ------------------------------------------------------------
# Bloco do curso técnico (copiado de ficha/curso.xlsx)
# ------------------------------------------------------------

def carregar_bloco_curso():
    """Lê ficha/curso.xlsx. Devolve None se o arquivo não existir."""
    if not CURSO.exists():
        return None
    wb = load_workbook(CURSO)
    src = wb.worksheets[0]
    h = z = None
    for r in range(1, src.max_row + 1):
        n = norm(src.cell(r, 1).value)
        if h is None and n == "disciplinas":
            h = r
        elif h is not None and n == "total":
            z = r
            break
    if h is None or z is None:
        wb.close()
        raise ErroFicha("curso.xlsx: preciso das linhas 'Disciplinas' e 'TOTAL' na coluna A.")
    # título = primeira linha preenchida acima de 'Disciplinas'
    t = next((r for r in range(1, h)
              if any(src.cell(r, c).value not in (None, "") for c in range(1, 16))), 1)

    pares, final = [], None
    for c in range(2, src.max_column + 1):
        v = norm(src.cell(h, c).value)
        if v == "c" and norm(src.cell(h, c + 1).value) == "f":
            pares.append((c, c + 1))
        elif v == "final":
            final = (c, c + 1)
    if len(pares) < 4 or final is None:
        wb.close()
        raise ErroFicha("curso.xlsx: a linha 'Disciplinas' precisa de 4 pares C/F e a coluna FINAL.")

    area_col = next((c for c in range(2, 16) if src.cell(t, c).value not in (None, "")), None)
    merges = [(m.min_col, m.min_row, m.max_col, m.max_row)
              for m in src.merged_cells.ranges if m.min_row >= t and m.max_row <= z]
    return {"wb": wb, "ws": src, "t": t, "h": h, "z": z, "area_col": area_col,
            "colunas": {1: pares[0], 2: pares[1], 3: pares[2], 4: pares[3], "final": final},
            "ate_col": final[1], "merges": merges}


def _copiar_estilo(src, dst):
    if src.has_style:
        dst.font = copy(src.font)
        dst.fill = copy(src.fill)
        dst.border = copy(src.border)
        dst.alignment = copy(src.alignment)
        dst.number_format = src.number_format
        dst.protection = copy(src.protection)


def _linha_vazia(ws, r, ate_col=11):
    return all(ws.cell(r, c).value in (None, "") for c in range(1, ate_col + 1))


def _limpar_bloco_antigo(ws, r0, r1, ate_col):
    """Esvazia A..K das linhas r0..r1 (valores, estilos e mesclagens dessa área)."""
    novas = []
    for m in list(ws.merged_cells.ranges):
        dentro = m.min_row >= r0 and m.max_row <= r1 and m.max_col <= ate_col
        if dentro:
            for rr in range(m.min_row, m.max_row + 1):
                for cc in range(m.min_col, m.max_col + 1):
                    if isinstance(ws._cells.get((rr, cc)), MergedCell):
                        del ws._cells[(rr, cc)]
        else:
            novas.append(m.coord)
    ws.merged_cells = MultiCellRange()
    for coord in novas:
        ws.merged_cells.add(MergedCellRange(ws, coord))
    for rr in range(r0, r1 + 1):
        for cc in range(1, ate_col + 1):
            c = ws.cell(rr, cc)
            c.value = None
            c.border = Border()
            c.fill = PatternFill()


def inserir_bloco_tecnico(ws, ultima, bloco, tec, personalizados):
    """Põe o bloco do curso técnico logo abaixo da lista de matérias."""
    t, h, z = bloco["t"], bloco["h"], bloco["z"]
    src, ate = bloco["ws"], bloco["ate_col"]
    altura = z - t + 1

    # onde começa: depois da lista e do espaçador (linha vazia sem borda)
    r = ultima + 1
    if _linha_vazia(ws, r) and not _tem_borda_inf(ws, r):
        r += 1
    inicio = r

    # o modelo ainda tem o bloco antigo "Itinerário Formativo"? substitui no lugar
    antigo = None
    if norm(ws.cell(inicio, 1).value).startswith("itinerario"):
        fim_antigo = next((rr for rr in range(inicio, ws.max_row + 1)
                           if norm(ws.cell(rr, 1).value) == "total"), None)
        if fim_antigo:
            antigo = fim_antigo - inicio + 1
            _limpar_bloco_antigo(ws, inicio, fim_antigo, ate)
            if altura > antigo:
                inserir_linhas(ws, fim_antigo + 1, altura - antigo, linha_modelo=ultima)
    if antigo is None:
        inserir_linhas(ws, inicio, altura, linha_modelo=ultima)

    # copia valores, estilos, alturas e mesclagens do curso.xlsx
    for rr in range(t, z + 1):
        destino_r = inicio + rr - t
        if src.row_dimensions[rr].height:
            ws.row_dimensions[destino_r].height = src.row_dimensions[rr].height
        for cc in range(1, ate + 1):
            d = ws.cell(destino_r, cc)
            if isinstance(d, MergedCell):
                continue
            s_ = src.cell(rr, cc)
            d.value = s_.value
            _copiar_estilo(s_, d)
    for (c1, r1, c2, r2) in bloco["merges"]:
        coord = f"{get_column_letter(c1)}{r1 - t + inicio}:{get_column_letter(c2)}{r2 - t + inicio}"
        ws.merged_cells.add(MergedCellRange(ws, coord))

    # título e nome da área
    tipo = tec.get("tipo_ensino") or ""
    area = tec.get("curso") or ""
    ws.cell(inicio, 1).value = tipo
    if bloco["area_col"]:
        ws.cell(inicio, bloco["area_col"]).value = area
    for col in (1, bloco["area_col"]):
        if col:
            c = ws.cell(inicio, col)
            c.alignment = Alignment(horizontal=c.alignment.horizontal or "center",
                                    vertical="center", shrink_to_fit=True)

    # matérias (insere linhas se passar das 5 do modelo)
    primeira = inicio + (h - t) + 1
    capacidade = z - h - 1
    extras = max(0, len(tec["materias"]) - capacidade)
    total_linha = inicio + (z - t)
    if extras:
        inserir_linhas(ws, total_linha, extras, linha_modelo=total_linha - 1)
    info = {"bimestres": set()}
    nomes = []
    for i, m in enumerate(tec["materias"]):
        nome = nome_exibicao(m["nome"], personalizados)
        _escrever_materia(ws, primeira + i, bloco["colunas"], m, nome, info,
                          estilo_modelo=True, altura_min=21.75)
        nomes.append(nome)
    inseridas = (altura - antigo if antigo and altura > antigo else
                 0 if antigo else altura) + extras
    return {"tipo_ensino": tipo, "curso": area, "materias": nomes,
            "bimestres": sorted(info["bimestres"], key=lambda x: (x == "final", str(x))),
            "linhas_inseridas": inseridas,
            "substituiu_bloco_antigo": bool(antigo)}


def _id_arquivo(dados, aba):
    numero = dados.get("aluno", {}).get("numero_chamada")
    bruto = str(numero).zfill(2) if numero not in (None, "") else (aba or "sem_numero")
    # Órion: inclui RA e ano letivo, para fichas de alunos diferentes com o mesmo
    # nº de chamada (turmas diferentes) não se sobrescreverem.
    ra = dados.get("aluno", {}).get("ra")
    if ra:
        bruto = f"{ra}_{dados.get('ano_letivo') or ''}_{bruto}"
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(bruto))


def preencher(dados: dict, aba=None) -> dict:
    """Gera a ficha do aluno a partir do modelo e devolve um resumo."""
    if not MODELO.exists():
        raise ErroFicha(f"Modelo da ficha não encontrado em: {MODELO}")

    wb = load_workbook(MODELO)
    try:
        ws = escolher_aba(wb, aba, dados.get("aluno", {}).get("numero_chamada"))
        linha_cab, colunas = achar_colunas(ws)
        primeira, ultima = achar_bloco(ws, linha_cab)

        materias = dados.get("materias", [])
        capacidade = ultima - primeira + 1
        extras = max(0, len(materias) - capacidade)
        if extras:
            inserir_linhas(ws, ultima + 1, extras, linha_modelo=ultima)

        resumo = {"aba": ws.title, "cabecalho": [], "bimestres": set(),
                  "materias": [], "linhas_inseridas": extras,
                  "situacao": dados.get("situacao")}
        _cabecalho(ws, dados, resumo)

        personalizados = carregar_nomes()
        for i, m in enumerate(materias):
            nome = nome_exibicao(m["nome"], personalizados)
            _escrever_materia(ws, primeira + i, colunas, m, nome, resumo)
            resumo["materias"].append(nome)

        resumo["bimestres"] = sorted(resumo["bimestres"], key=lambda x: (x == "final", str(x)))

        tec = dados.get("curso_tecnico")
        if tec and tec.get("materias"):
            resumo["avisos"] = []
            bloco = None
            try:
                bloco = carregar_bloco_curso()
                if bloco is None:
                    resumo["avisos"].append(
                        f"Boletim com curso técnico, mas {CURSO} não existe: bloco não adicionado.")
                else:
                    resumo["curso_tecnico"] = inserir_bloco_tecnico(
                        ws, ultima + extras, bloco, tec, personalizados)
            except ErroFicha as e:
                resumo["avisos"].append(str(e))
            finally:
                if bloco:
                    bloco["wb"].close()

        # Na Vercel não existe pasta para guardar arquivos: o Excel é montado na
        # memória e entregue na hora do download (ver resumo["conteudo"]).
        buf = io.BytesIO()
        wb.save(buf)
        resumo["arquivo"] = f"ficha_{_id_arquivo(dados, aba)}.xlsx"
        resumo["conteudo"] = buf.getvalue()
        return resumo
    finally:
        wb.close()
