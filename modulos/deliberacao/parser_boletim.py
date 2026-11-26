"""Transforma as tabelas/texto da página de resultado da SED em JSON.

ATENÇÃO: o HTML real do resultado ainda não foi visto, então este parser
é GENÉRICO (procura rótulos e cabeçalhos por palavras-chave). Se algum campo
vier vazio, chame /consultar com "bruto": true e ajuste as palavras-chave
abaixo (ROTULOS e RE_DISC) conforme o que a SED realmente mostra.
"""

import re
import unicodedata

# JS executado no navegador: lê todas as tabelas (expandindo colspan).
JS_TABELAS = """
tabelas => tabelas.map(t => ({
    nome: t.caption ? t.caption.innerText.trim() : "",
    linhas: Array.from(t.querySelectorAll("tr")).map(tr => {
        const out = [];
        Array.from(tr.querySelectorAll("th,td")).forEach(c => {
            const txt = c.innerText.replace(/\\s+/g, " ").trim();
            const n = c.colSpan || 1;
            for (let i = 0; i < n; i++) out.push(txt);
        });
        return out;
    }).filter(l => l.length > 0)
}))
"""

RE_DISC = re.compile(r"disciplina|componente|materia", re.I)
NUM = re.compile(r"^\d+([.,]\d+)?%?$")

ROTULOS = {
    "escola": ["escola", "unidade escolar", "nome da escola"],
    "serie": ["serie", "ano/serie", "serie/ano", "etapa", "ano/etapa",
              "serie/etapa"],
    "turma": ["turma"],
}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return s.lower().strip()


def _valor_rotulo(tabelas, texto, rotulos):
    alvos = [norm(r) for r in rotulos]

    # 1) dentro de tabelas: "Escola: XXX" ou células vizinhas "Escola" | "XXX"
    for t in tabelas:
        for linha in t["linhas"]:
            for i, cel in enumerate(linha):
                rot, sep, val = cel.partition(":")
                if sep and norm(rot) in alvos and val.strip():
                    return val.strip()
                if norm(cel).rstrip(": ") in alvos:
                    for prox in linha[i + 1:]:
                        if prox.strip() and prox != cel:
                            return prox.strip()

    # 2) no texto corrido da página
    linhas = [l.strip() for l in texto.splitlines() if l.strip()]
    for i, l in enumerate(linhas):
        partes = [p.strip() for p in re.split(r"\t+", l) if p.strip()]
        if len(partes) > 1 and norm(partes[0]).rstrip(": ") in alvos:
            return partes[1]
        rot, sep, val = l.partition(":")
        if sep and norm(rot) in alvos and val.strip():
            return val.strip()
        if norm(l).rstrip(": ") in alvos and i + 1 < len(linhas):
            return linhas[i + 1]
    return None


def _cabecalho(linhas, i):
    """Devolve (lista_de_nomes_das_colunas, indice_da_primeira_linha_de_dados)."""
    topo = linhas[i]
    tem_repetidas = any(
        topo[j] and topo[j] == topo[j + 1] for j in range(len(topo) - 1)
    )
    fim = i + 1
    nomes = list(topo)
    if tem_repetidas and i + 1 < len(linhas):  # cabeçalho em dois níveis
        sub = linhas[i + 1]
        nomes = []
        for j in range(max(len(topo), len(sub))):
            a = topo[j] if j < len(topo) else ""
            b = sub[j] if j < len(sub) else ""
            nomes.append(" ".join(dict.fromkeys(x for x in (a, b) if x)))
        fim = i + 2
    return nomes, fim


def _materias(tabelas):
    por_nome = {}
    for t in tabelas:
        linhas = t["linhas"]
        achou = None
        for i, linha in enumerate(linhas[:4]):
            if any(RE_DISC.search(norm(c)) for c in linha):
                achou = i
                break
        if achou is None:
            continue

        cab, ini = _cabecalho(linhas, achou)
        idx = next((j for j, h in enumerate(cab) if RE_DISC.search(norm(h))), 0)

        for linha in linhas[ini:]:
            if idx >= len(linha) or not linha[idx].strip():
                continue
            nome = linha[idx].strip()
            if RE_DISC.search(norm(nome)):
                continue
            m = por_nome.setdefault(norm(nome), {
                "nome": nome, "notas": {}, "faltas": None,
                "frequencia": None, "situacao": None,
            })
            for j, h in enumerate(cab):
                if j == idx or j >= len(linha):
                    continue
                v = linha[j].strip()
                n = norm(h)
                if "freq" in n:
                    m["frequencia"] = m["frequencia"] or v or None
                elif "falta" in n or "ausenc" in n:
                    m["faltas"] = m["faltas"] or v or None
                elif "situac" in n or "resultado" in n:
                    m["situacao"] = m["situacao"] or v or None
                else:
                    m["notas"][h or f"coluna_{j + 1}"] = v
    return list(por_nome.values())


def montar_boletim(tabelas, texto, ano_letivo):
    r = {
        "ano_letivo": ano_letivo,
        "escola": _valor_rotulo(tabelas, texto, ROTULOS["escola"]),
        "serie": _valor_rotulo(tabelas, texto, ROTULOS["serie"]),
        "turma": _valor_rotulo(tabelas, texto, ROTULOS["turma"]),
        "materias": _materias(tabelas),
    }
    avisos = [f"Campo '{k}' não identificado."
              for k in ("escola", "serie") if not r[k]]
    if not r["materias"]:
        avisos.append("Nenhuma matéria identificada.")
    if avisos:
        r["avisos"] = avisos + ["Use \"bruto\": true para ver as tabelas originais."]
    return r


# ============================================================
# FONTE PRINCIPAL: objeto JSON "oBoletim" embutido na página da SED
# ============================================================

import json as _json


def _vazio(v):
    return v is None or str(v).strip() in ("", "-")


def _num(v):
    """'7' -> 7 | '7,5' -> 7.5 | '90%' -> 90 | '-' -> None"""
    if _vazio(v):
        return None
    t = str(v).strip().replace("%", "").replace(",", ".")
    try:
        f = float(t)
    except ValueError:
        return None
    return int(f) if f == int(f) else f


def _nota(v):
    """Nota numérica quando der; senão devolve o conceito (ex.: 'AT')."""
    if _vazio(v):
        return None
    n = _num(v)
    return n if n is not None else str(v).strip()


def _texto(v):
    return None if _vazio(v) else str(v).strip()


def _bimestre(b):
    tem = bool(b.get("TemDados"))
    faltas = _num(b.get("DsFalta"))
    if faltas is None and tem:
        faltas = 0  # "-" com dados lançados (ex.: 100% de frequência) = sem faltas
    return {
        "nota": _nota(b.get("DsNota")),
        "faltas": faltas,
        "frequencia": _num(b.get("DsPFrequencia")),
        "ausencias_compensadas": _num(b.get("DsAusenciaCompensada")),
        "situacao": _texto(b.get("SG_Situacao_Aluno")),
        "tem_dados": tem,
    }


def _disciplina(d):
    bims = {}
    final = None
    for b in d.get("Bimestres", []):
        cod = str(b.get("DsBimestre", "")).strip()
        if cod == "0":          # "0" = Conselho Final / totais do ano
            final = _bimestre(b)
        elif cod.isdigit():
            item = _bimestre(b)
            item["bimestre"] = int(cod)
            bims[int(cod)] = item
    lista = [bims[k] for k in sorted(bims)]
    return {
        "nome": (d.get("DsDisciplina") or "").strip(),
        "codigo": d.get("CdDisciplina"),
        "bimestres": [
            {"bimestre": x["bimestre"], **{k: v for k, v in x.items() if k != "bimestre"}}
            for x in lista
        ],
        "final": final,
    }


def _serie_da_turma(turma):
    m = re.search(r"(\d+\s*[ªº°]\s*(?:S[ÉE]RIE|ANO))", turma or "", re.I)
    return re.sub(r"\s+", " ", m.group(1)).upper() if m else None


def _letra_turma(turma):
    m = re.search(r"[ªº°]\s*(?:S[ÉE]RIE|ANO)\s+([A-Z])\b", turma or "", re.I)
    return m.group(1).upper() if m else None


def _situacao(resultado):
    """Resultado final da SED -> Aprovado / Reprovado / Cursando.

    Enquanto a SED não publicar o resultado final ("-"), o aluno está Cursando.
    """
    if not resultado:
        return "Cursando"
    n = norm(resultado)
    if "reprov" in n or "retid" in n:
        return "Reprovado"
    if "aprov" in n or "promov" in n:
        return "Aprovado"
    return resultado.strip().capitalize()  # ex.: Transferido, Evadido


def _curso_da_turma(turma):
    """'6082 - DESENVOLVIMENTO DE SISTEMAS - 2ª SERIE B ...' -> 'DESENVOLVIMENTO DE SISTEMAS'."""
    partes = [p.strip() for p in (turma or "").split(" - ") if p.strip()]
    if len(partes) >= 3:
        return partes[1]
    return None


def _eh_tecnico(tipo_ensino):
    """'EDUCAÇÃO PROFISSIONAL TÉCNICO' (tipo 99). O ensino médio 'COM HABILITAÇÃO
    PROFISSIONAL' não conta: é a parte regular do aluno."""
    return "tecnic" in norm(tipo_ensino)


def _escola(ds):
    m = re.match(r"\s*(\d+)\s*-\s*(.+)", ds or "")
    return (m.group(1), m.group(2).strip()) if m else (None, (ds or "").strip())


def montar_de_oboletim(obj):
    """Converte o objeto oBoletim (já em dict) no JSON final da API."""
    unidades = []
    for tp in obj.get("TpsEnsino", []):
        for u in tp.get("Unidades", []):
            cod, nome_escola = _escola(u.get("DsEscola"))
            unidades.append({
                "escola": nome_escola,
                "codigo_escola": cod,
                "diretoria": _texto(u.get("DsDiretoria")),
                "tipo_ensino": _texto(u.get("DsTpEnsino")),
                "serie": _serie_da_turma(u.get("DsTurma")),
                "turma_letra": _letra_turma(u.get("DsTurma")),
                "numero_chamada": u.get("NumeroAluno"),
                "turma": _texto(u.get("DsTurma")),
                "curso": _curso_da_turma(u.get("DsTurma")),
                "resultado_final": _texto(tp.get("DsSituacao")),
                "situacao": _situacao(_texto(tp.get("DsSituacao"))),
                "materias": [_disciplina(d) for d in u.get("Disciplinas", [])],
            })

    saida = {
        "ano_letivo": _texto(obj.get("DsAno")),
        "aluno": {"nome": _texto(obj.get("DsNome")), "ra": _texto(obj.get("DsRa"))},
    }
    if unidades:
        # Boletins com curso técnico trazem duas partes: o ensino regular (notas
        # principais) e a "Educação Profissional Técnico" (bloco do curso).
        tecnicas = [u for u in unidades if _eh_tecnico(u["tipo_ensino"])]
        regulares = [u for u in unidades if not _eh_tecnico(u["tipo_ensino"])]
        if tecnicas and regulares:
            principal, curso_tecnico = regulares[0], tecnicas[0]
        else:
            principal, curso_tecnico = unidades[0], None
        saida.update(principal)
        saida["aluno"]["numero_chamada"] = (
            principal["numero_chamada"] or obj.get("NumeroAluno"))
        if curso_tecnico is not None:
            saida["curso_tecnico"] = curso_tecnico
        outras = [u for u in unidades if u is not principal and u is not curso_tecnico]
        if outras:
            saida["outras_unidades"] = outras
    else:
        saida["avisos"] = ["Nenhuma unidade/matéria encontrada no boletim."]
    return saida


def ler_oboletim(texto_js):
    """Recebe a string JSON do oBoletim e devolve dict (ou None se inválida)."""
    try:
        obj = _json.loads(texto_js)
    except (TypeError, ValueError):
        return None
    return obj if isinstance(obj, dict) else None


def sem_brasao(obj):
    """Remove a imagem base64 (enorme) e o código interno do aluno."""
    return {k: v for k, v in obj.items() if k not in ("ImagemBrasao", "CdAluno")}


# ============================================================
# ÓRION (Vercel): leitura do boletim a partir da página salva da SED
# ============================================================

_RE_OBOLETIM = [
    re.compile(r"var\s+oBoletim\s*=\s*'(.*?)'\s*;\s*</script>", re.S),
    re.compile(r'var\s+oBoletim\s*=\s*"(.*?)"\s*;\s*</script>', re.S),
    re.compile(r"oBoletim\s*=\s*'(.*?)'\s*;", re.S),
]


def _desescapar_js(txt):
    """Desfaz as barras de um texto JavaScript entre aspas (\\' \\\\ \\u00e7 \\x41...)."""
    def troca(m):
        g = m.group(1)
        if g[0] in "ux" and len(g) > 1:
            return chr(int(g[1:], 16))
        return {"n": "\n", "t": "\t", "r": "\r"}.get(g, g)
    return re.sub(r"\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)", troca, txt, flags=re.S)


def extrair_boletim(texto):
    """Acha o objeto oBoletim em: JSON puro, trecho copiado ou HTML inteiro da página.

    Devolve dict ou None. (SUPOSIÇÃO: a página real da SED guarda o boletim em
    `var oBoletim = '...'`, como o protótipo original lia; não foi testado com
    uma página salva de verdade.)
    """
    t = (texto or "").strip().lstrip("﻿")
    if not t:
        return None
    versoes = []
    if t.startswith("{"):
        versoes.append(t)  # JSON puro
    for padrao in _RE_OBOLETIM:
        m = padrao.search(t)
        if m:  # texto de JavaScript entre aspas: as barras (\\u00aa, \\') precisam ser desfeitas primeiro
            versoes += [_desescapar_js(m.group(1)), m.group(1)]
            break
    for v in versoes:
        obj = ler_oboletim(v)
        if obj and ("TpsEnsino" in obj or "DsNome" in obj):
            return obj
    return None
