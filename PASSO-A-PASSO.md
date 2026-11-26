# Como colocar o Órion na internet (Vercel) — passo a passo

Tempo: cerca de 20 minutos. Custo: o plano grátis das duas ferramentas basta para começar
(veja "Limites" no fim). Você vai precisar de um e-mail da escola ou pessoal para criar as contas.

## 1. Criar as contas (grátis)
1. **GitHub**: https://github.com → *Sign up*. (Guarda o código do Órion.)
2. **Vercel**: https://vercel.com → *Sign Up* → *Continue with GitHub*. (Coloca o Órion no ar.)

## 2. Enviar o projeto para o GitHub
1. No GitHub, clique em **New repository**. Nome: `orion`. Marque **Private** (privado!). Clique em *Create repository*.
2. Descompacte o `orion.zip` no computador.
3. Na página do repositório novo, clique em **uploading an existing file** e arraste **o conteúdo** da pasta `orion`
   (as pastas `modulos`, `nucleo`, `public`, `templates`, `tests` e os arquivos `app.py`, `requirements.txt`, `vercel.json`, `.python-version`…).
   Clique em **Commit changes**.
   > Não envie a pasta `dados` (só existe se você testou no computador) — ela é ignorada.

## 3. Criar o projeto na Vercel
1. Na Vercel: **Add New… → Project**. Escolha o repositório `orion` → **Import**.
2. Se pedir "Framework Preset", deixe **FastAPI** ou **Other**. Não mude mais nada.
3. **Ainda não clique em Deploy.** Antes, crie o banco (passo 4).

## 4. Criar o banco de dados (Postgres)
1. Na Vercel, abra a aba **Storage** (menu de cima) → **Create Database** → escolha **Neon (Postgres)**.
2. Região: **São Paulo (sa-east-1)**, se aparecer; senão a mais próxima.
3. Conecte o banco ao projeto `orion` quando perguntar (marque *Production*, *Preview* e *Development*).
   Isso cria sozinho a variável `DATABASE_URL` (ou `POSTGRES_URL`). O Órion aceita as duas.

## 5. Uma chave de segurança (recomendado)
Em **Settings → Environment Variables**, crie:
- Nome: `ORION_SEGREDO`
- Valor: uma frase longa e aleatória (mínimo 16 letras), por exemplo digitada de qualquer jeito: `kj82hd9Qx-escola-lua-7731-paz`.
Guarde essa frase; ela protege o login. (Se esquecer de criar, o Órion cria uma sozinha e guarda no banco.)

## 6. Publicar
1. Clique em **Deploy** (ou, se já tinha feito, em *Deployments → … → Redeploy*).
2. Espere ficar verde. Clique no endereço (algo como `orion-escola.vercel.app`).
3. Na primeira vez o Órion pede para criar o **administrador**. Depois, em *Administração → Pessoas e acessos*,
   cadastre as outras pessoas e marque quais sistemas cada uma pode usar.

## 7. Testes depois de publicar
- Entre com o administrador e abra os quatro sistemas.
- **Ponto:** no celular/tablet da entrada, abra *Ponto → Terminal de ponto* e permita a câmera
  (o endereço da Vercel já é seguro, não precisa de certificado).
- **Ficha de deliberação:** siga os 3 passos da tela com o boletim de um aluno de verdade
  (esta parte ainda **não foi testada com uma página real da SED**: se der "não encontrei o boletim", me envie o arquivo salvo).

## 8. Endereço próprio (opcional)
Vercel → *Settings → Domains*. A escola pode usar um domínio dela, ex.: `orion.suaescola.com.br`.

## Cuidados importantes
- **Dados de alunos e funcionários** (LGPD): mantenha o repositório **privado**, use senhas boas e só cadastre usuários necessários.
- **Cópia de segurança:** *Administração → Cópia de segurança → Baixar* (faça toda semana). O Neon também guarda um histórico
  de recuperação por poucos dias no plano grátis.
- **Atualizar o Órion:** troque os arquivos no GitHub; a Vercel publica sozinha.
- **Testar no computador** (opcional): `pip install -r requirements.txt` e `python app.py` → http://127.0.0.1:8000
  (sem `DATABASE_URL` ele usa um arquivo local em `dados/`).

## Limites do plano grátis (ATENÇÃO — conferir na hora)
- O plano **Hobby** da Vercel é, pelos termos dela, para uso **não comercial**; para uma escola pública costuma servir,
  mas confira os termos atuais. Se precisar, o plano Pro é pago.
- O Neon grátis "dorme" quando fica parado e a primeira visita pode levar 1–3 segundos a mais.
- Cada envio de arquivo é limitado a ~4,5 MB (por isso a ficha envia só o trecho do boletim).
