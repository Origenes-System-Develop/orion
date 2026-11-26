# Órion — sistema da escola (versão para a Vercel)

Site único com login e quatro sistemas: **Ficha de deliberação**, **Biblioteca**, **Ponto (QR code)** e **Refeitório**, mais **Alunos** e **Administração** (pessoas e acessos, configurações, cópia de segurança, registro de ações).

**Para publicar, leia o `PASSO-A-PASSO.md`.**

## Tecnologia
Python 3.12 + FastAPI + Jinja2, banco **Postgres** (Neon, pela Vercel). Sem `DATABASE_URL` usa SQLite em `dados/` (só para testar). Nada é gravado em disco: os Excel são gerados na hora do clique.

## Testar no computador
```
pip install -r requirements.txt
python app.py            # http://127.0.0.1:8000
python -m pytest tests   # 29 testes (SQLite)
TEST_DATABASE_URL=postgresql://... python -m pytest tests   # os mesmos, num Postgres
```

## Estrutura
- `app.py` — entrada (a Vercel detecta a variável `app`); `vercel.json`, `requirements.txt`, `.python-version`
- `nucleo/` — banco (`db.py`: Postgres/SQLite), páginas e login (`web.py`), cópia de segurança, QR
- `modulos/` — um arquivo por sistema; `modulos/deliberacao/` tem a leitura do boletim e o preenchimento da ficha
- `templates/` e `public/static/` — telas e visual (`orion.css`)

## Os sistemas
- **Ficha de deliberação**: a pessoa consulta o boletim no site da SED (ela mesma resolve o CAPTCHA), salva a página (Ctrl+S) e envia o arquivo; o Órion lê o boletim e gera a ficha (Excel) com o modelo em `modulos/deliberacao/ficha/modelo.xlsx`. Fica um histórico e a ficha pode ser baixada de novo.
- **Biblioteca**: cadastrar livros (cada cópia ganha um código tipo `L00001` e etiqueta com QR para imprimir), emprestar (código + RA), receber devolução (bom estado / danificado / perdido, ou renovar), lista de atrasados (imprimível), histórico por livro e por aluno. Limites e prazo em *Administração → Configurações*.
- **Ponto**: cada funcionário tem um link pessoal ("Meu ponto") que mostra no celular um QR que **muda a cada 30 s**. Um tablet/celular na entrada abre **Terminal de ponto** e lê o QR (1ª leitura do dia = entrada, 2ª = saída…). Alternativas: leitor USB de código, ou cartão impresso com QR fixo (desligado por padrão, menos seguro). Correções manuais exigem justificativa e nunca apagam o original. Relatório mensal na tela/impressão e em Excel.
- **Refeitório**: alimentos com unidade (kg/L/un) e embalagem opcional (ex.: saco = 5 kg). Dá para digitar "1 saco e 1/3", "meio saco", "500 g". O Órion mostra como entendeu e pede confirmação antes de salvar. Entradas (com validade), saídas, contagem da prateleira, desfazer lançamento, alerta de estoque baixo e de validade, relatório de **Pedido** (tela, impressão, Excel).

## Câmera do Terminal de ponto
Precisa de HTTPS — a Vercel já fornece. No tablet, permita a câmera na primeira vez. Sem câmera, use um leitor USB.

## Como trocar os modelos depois
- **Ficha de deliberação**: substitua `modulos/deliberacao/ficha/modelo.xlsx` (mesma estrutura). Bloco do curso técnico: `ficha/curso.xlsx`.
- **Folha de ponto** (provisória): função `relatorio_xlsx` de `modulos/ponto.py` e `templates/ponto/relatorio.html`.
- **Refeitório** (provisório): `modulos/refeitorio.py` (`pedido_sugerido`, `pedido_xlsx`).

## SUPOSIÇÕES a confirmar (marcadas como palpite)
1. Nome **Órion** é provisório.
2. Biblioteca: prazo 14 dias, limite 2 livros por aluno, bloqueia quem está com atraso (configurável; dá para "Liberar").
3. Ponto: o pedido original citava "facial"; foi feito por **QR**. Relatório mensal em formato **próprio** — falta o modelo oficial da escola.
4. Refeitório: pedido sugerido = estoque ideal − atual (ou 2× o mínimo), em embalagens inteiras. Falta a pesquisa do João.
5. Ficha: saída em **Excel**; PDF não foi feito.
6. **Ficha da SED:** a leitura procura `var oBoletim = '...'` na página salva (como o protótipo original lia). Não foi testada com uma página salva de verdade da SED.
7. Visual inspirado no estilo institucional do Sala do Futuro; o site de referência não pôde ser aberto durante a construção.
8. `vercel.json` fixa a região de São Paulo (`gru1`); se o plano não permitir, remova o arquivo.
