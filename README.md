# Python RSS Reader

![RSS](https://img.shields.io/badge/RSS-FFA500?style=for-the-badge&logo=rss&logoColor=white)
![Python](https://img.shields.io/badge/Python-FFD43B?style=for-the-badge&logo=python&logoColor=blue)
![Flask](https://img.shields.io/badge/Flask-000000?style=for-the-badge&logo=flask&logoColor=white)
![HTML5](https://img.shields.io/badge/HTML5-E34F26?style=for-the-badge&logo=html5&logoColor=white)
![CSS3](https://img.shields.io/badge/CSS3-1572B6?style=for-the-badge&logo=css3&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-323330?style=for-the-badge&logo=javascript&logoColor=F7DF1E)

Leitor de feeds RSS local construído com **Flask** e **Flask-SQLAlchemy**, projetado para uso em rede local (sem sistema de autenticação) e com importação de feeds via arquivos **OPML**.

---

## Arquitetura Atual

- **Ponto de entrada (`run.py`):** inicializa a aplicação via `create_app()` na porta `5000` (`0.0.0.0`, `debug=True`).
- **Configuração (`config.py`, `app/__init__.py`):** registra o Blueprint principal e instancia o objeto `db` (`SQLAlchemy`).
- **Modelos (`app/models.py`):** hierarquia relacional composta por `Category`, `Subcategory`, `Feed` e `Entry`.
- **Ingestão e Parsing (`app/fetch_scripts.py`):**
  - `parse_opml_to_df`: leitura de OPML em 3 níveis (`Categoria` → `Subcategoria` → `Feed`) usando `xml.etree.ElementTree` e `pandas`.
  - `fetch_rss_feed`: coleta de entradas RSS usando `feedparser`.
- **Rotas Web (`app/routes.py`):**
  - `GET /` — página inicial.
  - `GET, POST /import_opml` — upload e importação de OPML.
  - `GET /category/<int:category_id>/entries` — listagem de entradas por categoria.
  - `POST /update_feeds` — atualização dos feeds cadastrados.

## Estrutura do Repositório

```text
Python_Rss_Reader/
├── run.py                  # Inicializador Flask
├── config.py               # Configurações da aplicação
├── app/
│   ├── __init__.py         # Application factory e SQLAlchemy
│   ├── models.py           # Category, Subcategory, Feed, Entry
│   ├── routes.py           # Blueprint e rotas web
│   ├── fetch_scripts.py    # Parser OPML e coleta RSS
│   ├── utils.py            # Utilitários auxiliares
│   ├── opml_test.opml      # Arquivo OPML de exemplo/teste
│   ├── static/             # CSS, JS, fontes e ícones
│   └── templates/          # Templates Jinja2
├── Old/                    # Versões/arquivos anteriores preservados
└── tmp/                    # Diretório auxiliar local
```

## Requisitos e Execução

Dependências identificadas nos imports do código: `Flask`, `Flask-SQLAlchemy`, `SQLAlchemy`, `feedparser`, `pandas`, `tabulate`, `Werkzeug`.

```bash
python3 run.py
```

Acesse `http://localhost:5000` no navegador.

## Formato OPML Suportado

```text
Outline [Category]
└── Outline [Category]
    └── Outline [Sub-Category]
        ├── Outline [Feed]
        └── Outline [Feed]
```

## Estado Atual e Limitações Conhecidas

- **Base funcional pronta para expansão:** o projeto será expandido futuramente.
- Ainda não possui `requirements.txt` nem suíte de testes automatizados.
- `run.py` executa com `debug=True` e sem autenticação (uso restrito à rede local).
