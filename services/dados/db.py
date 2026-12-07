"""
services/dados/db.py — O banco SQLite do Automatic (um arquivo so, por maquina).

POR QUE SQLITE (2026-09-28): os dados viviam em JSONs gravados com `open("w")`
direto — que ZERA o arquivo antes de escrever (morrer nesse instante corrompe) —
e o bot e a UI do Reflex sao PROCESSOS separados mexendo nos mesmos arquivos (o
RLock da agenda so protege dentro de um processo). No SQLite cada gravacao e uma
transacao: entra inteira ou nao entra, e em modo WAL varios processos convivem.
E stdlib — nenhum pacote novo no pacotes_automacao.

ONDE FICA: em APP_LOCAL_DIR (%LOCALAPPDATA%\\Automatic), NAO em data/. O WAL
escreve automatic.db, -wal e -shm a cada gravacao; dentro do projeto isso
dispararia o hot-reload do `reflex run` no meio de um fluxo (mesmo bug do .tmp
do checkpoint, 2026-08-11). De quebra, sobrevive as atualizacoes sem regra.

MIGRACAO DOS JSONs: na primeira conexao de cada processo, cada JSON antigo
ainda nao importado e lido, inserido no banco e renomeado para
`*.json.migrado` (backup — nada e apagado). A tabela `migracoes_json` registra
o que ja foi importado: se o updater (copia aditiva) trouxer o JSON de volta
do zip, ele e ignorado em vez de sobrescrever o que ja esta no banco.

ESQUEMA VERSIONADO: `PRAGMA user_version` + lista `_ESQUEMA`. Para evoluir o
banco, ACRESCENTE um item no fim da lista — nunca edite um que ja rodou.
"""

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from services.paths import APP_LOCAL_DIR, CHECKPOINTS_DIR, DATA_DIR

DB_PATH = APP_LOCAL_DIR / "automatic.db"

# Cada item leva o banco da versao N para N+1.
_ESQUEMA: list[str] = [
    # v1 — 2026-09-28: usuarios do bot, credenciais do bot, presets da Requisicao.
    """
    CREATE TABLE migracoes_json (
        nome        TEXT PRIMARY KEY,
        migrado_em  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );

    -- Whitelist do bot (bot/usuarios.py): quem pode falar com ele.
    CREATE TABLE bot_usuarios (
        chat_id  TEXT PRIMARY KEY,
        nome     TEXT NOT NULL
    );

    -- Matricula de cada pessoa no Assyst (bot/services/credencial_servico.py).
    -- A SENHA nao fica aqui: continua no Cofre do Windows (keyring).
    CREATE TABLE bot_credenciais (
        chat_id    TEXT PRIMARY KEY,
        matricula  TEXT NOT NULL
    );

    -- Presets da Requisicao (services/requisicao_presets.py). `ordem` preserva
    -- a ordem em que os valores foram cadastrados (e a dos botoes no bot).
    CREATE TABLE requisicao_presets (
        campo  TEXT NOT NULL,
        valor  TEXT NOT NULL,
        ordem  INTEGER NOT NULL,
        PRIMARY KEY (campo, valor)
    );
    """,
    # v2 — 2026-09-28: Bases de Conhecimento. Cada tecnico cadastra as proprias;
    # o kb_configs.json versionado era SOBRESCRITO pelo updater a cada
    # atualizacao (robocopy copia por cima), apagando os cadastros locais.
    # `id` preserva a ordem de cadastro.
    """
    CREATE TABLE kb_bases (
        id           INTEGER PRIMARY KEY,
        keyword      TEXT NOT NULL,
        nome_artigo  TEXT NOT NULL
    );
    """,
    # v3 — 2026-09-28: tarefas. Nasce com a agenda do Iniciar Atendimento
    # (bot/agenda.py, tipo 'atendimento'), mas ja no formato da futura fila de
    # tarefas de todos os fluxos: `tipo` diz qual fluxo, `dados` (JSON) leva os
    # parametros dele, `executar_em` NULL significara "assim que possivel".
    """
    CREATE TABLE tarefas (
        id                 TEXT PRIMARY KEY,
        tipo               TEXT NOT NULL,
        chat_id            INTEGER,
        quem               TEXT NOT NULL DEFAULT '',
        dados              TEXT NOT NULL DEFAULT '{}',
        executar_em        REAL,
        executar_em_label  TEXT NOT NULL DEFAULT '',
        status             TEXT NOT NULL,
        detalhe            TEXT NOT NULL DEFAULT '',
        criado_em          TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        atualizado_em      TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    CREATE INDEX tarefas_status ON tarefas (status, executar_em);
    """,
    # v4 — 2026-09-28: checkpoints (services/dados/checkpoint.py) e config do app.
    # `extra` (JSON) guarda os campos livres de cada linha (salvo_em,
    # concluido_em, numero=/usuario= da Requisicao...). `numero_filho` e coluna
    # propria para poder consultar "quais filhos esse pai gerou" e vice-versa.
    """
    CREATE TABLE checkpoints (
        chave          TEXT PRIMARY KEY,
        total          INTEGER NOT NULL,
        criado_em      TEXT NOT NULL,
        atualizado_em  TEXT NOT NULL,
        concluido      INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE checkpoint_linhas (
        chave         TEXT NOT NULL REFERENCES checkpoints (chave) ON DELETE CASCADE,
        idx           INTEGER NOT NULL,
        status        TEXT NOT NULL,
        numero_filho  TEXT NOT NULL DEFAULT '',
        extra         TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (chave, idx)
    );
    CREATE INDEX checkpoint_linhas_filho ON checkpoint_linhas (numero_filho);

    -- Configuracoes soltas do app (ex.: 'matricula' de quem usa a UI).
    CREATE TABLE app_config (
        chave  TEXT PRIMARY KEY,
        valor  TEXT NOT NULL
    );
    """,
    # v5 — 2026-09-29: checkpoints viram HISTORICO (pagina "Meus fluxos").
    # Antes a chave era a PK e o "Do zero" apagava a rodada anterior; agora
    # cada rodada ganha um `id` e a chave pode repetir — quem retoma olha so a
    # rodada mais recente da chave (maior id). `fluxo`/`origem`/`matricula`
    # dizem o que rodou, de onde (ui/bot) e com qual login. `referencia` e o
    # chamado da linha quando ele e conhecido de antemao (modo So Base).
    # As rodadas antigas recebem o fluxo deduzido pela chave; origem/matricula
    # ficam vazias (nao ha como saber).
    """
    CREATE TABLE checkpoints_v5 (
        id             INTEGER PRIMARY KEY,
        chave          TEXT NOT NULL,
        fluxo          TEXT NOT NULL DEFAULT '',
        origem         TEXT NOT NULL DEFAULT '',
        matricula      TEXT NOT NULL DEFAULT '',
        total          INTEGER NOT NULL,
        criado_em      TEXT NOT NULL,
        atualizado_em  TEXT NOT NULL,
        concluido      INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO checkpoints_v5 (chave, fluxo, total, criado_em, atualizado_em, concluido)
        SELECT chave,
               CASE WHEN chave LIKE 'bc\\_%' ESCAPE '\\' THEN 'desmembramento_bc'
                    WHEN chave LIKE 'req\\_%' ESCAPE '\\' THEN 'requisicao'
                    ELSE 'desmembramento' END,
               total, criado_em, atualizado_em, concluido
        FROM checkpoints;
    CREATE TABLE checkpoint_linhas_v5 (
        checkpoint_id  INTEGER NOT NULL REFERENCES checkpoints_v5 (id) ON DELETE CASCADE,
        idx            INTEGER NOT NULL,
        status         TEXT NOT NULL,
        numero_filho   TEXT NOT NULL DEFAULT '',
        referencia     TEXT NOT NULL DEFAULT '',
        extra          TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (checkpoint_id, idx)
    );
    INSERT INTO checkpoint_linhas_v5 (checkpoint_id, idx, status, numero_filho, extra)
        SELECT c.id, l.idx, l.status, l.numero_filho, l.extra
        FROM checkpoint_linhas l JOIN checkpoints_v5 c ON c.chave = l.chave;
    DROP TABLE checkpoint_linhas;
    DROP TABLE checkpoints;
    ALTER TABLE checkpoints_v5 RENAME TO checkpoints;
    ALTER TABLE checkpoint_linhas_v5 RENAME TO checkpoint_linhas;
    CREATE INDEX checkpoints_chave ON checkpoints (chave, id);
    CREATE INDEX checkpoints_matricula ON checkpoints (matricula, id);
    CREATE INDEX checkpoint_linhas_filho ON checkpoint_linhas (numero_filho);
    """,
    # v6 — 2026-10-01: tipos de solicitação da Requisição — o "guia" que o
    # Assistente usa para deduzir Item/Categoria/Resumo/descrição de pedidos
    # como "atualização de java nos tombos ...". Editável em Configurações.
    # `sinonimos`: palavras que o técnico usa para pedir este tipo (vírgula).
    # `descricao`: modelo; {tombo} vira os 6 dígitos de cada tombo e
    # {edificio} o edifício do pedido.
    # Nasce com os tipos que o usuário pediu nesta conversa (30/09).
    # ATENÇÃO: nada de ';' nos textos — o script é quebrado por ';'.
    """
    CREATE TABLE requisicao_tipos (
        id         INTEGER PRIMARY KEY,
        nome       TEXT NOT NULL,
        sinonimos  TEXT NOT NULL DEFAULT '',
        item       TEXT NOT NULL,
        categoria  TEXT NOT NULL DEFAULT 'Configuração',
        resumo     TEXT NOT NULL DEFAULT 'Requisição de Serviço',
        descricao  TEXT NOT NULL
    );
    INSERT INTO requisicao_tipos (nome, sinonimos, item, descricao) VALUES
        ('Atualização de Java', 'java, atualizar java, instalar java',
         'Softwares e Aplicativos',
         'Solicito atualização de Java na máquina de tombo: {tombo}.'),
        ('Limpeza de disco', 'limpeza de disco, limpar disco, disco cheio',
         'Computador',
         'Solicito limpeza de disco na máquina de tombo: {tombo}.'),
        ('Visita técnica preventiva', 'preventiva, visita técnica, manutenção preventiva',
         'Computador',
         'Solicito visita técnica preventiva nas máquinas da unidade. Segue o número do tombo: {tombo}.'),
        ('Instalação de micro', 'instalar micro, instalação de computador, instalar computador, micro novo',
         'Computador',
         'Solicito instalação do micro de tombo {tombo} na unidade {edificio}.')
    """,
    # v7 — 2026-10-01: a tabela da v6 sai. Os tipos de solicitação viraram
    # arquivo de texto na base de conhecimento do Assistente
    # (services/agente/conhecimento/tipos_solicitacao.md) — conhecimento
    # centralizado num lugar só, levado a todos pelo updater (decisão do
    # usuário). Conferido antes: só havia os 4 tipos originais, já no arquivo.
    """
    DROP TABLE IF EXISTS requisicao_tipos
    """,
    # v8 — 2026-10-08: registro dos pedidos ao Assistente (services/agente/
    # registro.py) — diagnóstico, estudo dos pedidos reais (viram casos do
    # eval) e medição. Só nesta máquina; apagado sozinho depois de 30 dias.
    # `chamadas` e `resultado` são JSON. `desfecho`: resposta | pendente |
    # executou | confirmou | simulou | retomou | refez | cancelou | erro.
    """
    CREATE TABLE agente_pedidos (
        id             INTEGER PRIMARY KEY,
        quando         TEXT NOT NULL,
        matricula      TEXT NOT NULL DEFAULT '',
        modelo         TEXT NOT NULL DEFAULT '',
        pedido         TEXT NOT NULL DEFAULT '',
        dominios       TEXT NOT NULL DEFAULT '',
        rede           INTEGER NOT NULL DEFAULT 0,
        idas           INTEGER NOT NULL DEFAULT 0,
        tokens_entrada INTEGER NOT NULL DEFAULT 0,
        tokens_saida   INTEGER NOT NULL DEFAULT 0,
        ms             INTEGER NOT NULL DEFAULT 0,
        chamadas       TEXT NOT NULL DEFAULT '[]',
        resposta       TEXT NOT NULL DEFAULT '',
        plano          TEXT NOT NULL DEFAULT '',
        desfecho       TEXT NOT NULL DEFAULT '',
        resultado      TEXT NOT NULL DEFAULT '[]',
        erro           TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX agente_pedidos_quando ON agente_pedidos (quando)
    """,
    # v9 — 2026-10-28: os Presets da Requisição saem. O /requisicao do bot e o
    # Assistente passam a ler o banco de referência (services/dados/
    # referencia.py; itens em conhecimento/referencia/itens.md) — dado
    # escrito por gente mora em .md, versionado. Conferido antes: os valores
    # já estavam lá (técnicos, filas, edifícios) ou foram para o itens.md.
    """
    DROP TABLE IF EXISTS requisicao_presets
    """,
    # v10 — 2026-11-16: o que é preciso para RODAR DE NOVO um lote do
    # Desmembramento (modo, base, descrição, CSV, chamados/tombos, PDF), pela
    # chave do checkpoint. É o "Retomar" da página "Meus fluxos"
    # (services/dados/memoria_lote.py). Um por chave: o último lote rodado
    # com aquela chave, que é o da rodada vigente.
    """
    CREATE TABLE lotes (
        chave          TEXT PRIMARY KEY,
        parametros     TEXT NOT NULL DEFAULT '{}',
        atualizado_em  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    )
    """,
    # v11 — 2026-12-07: toda alteração feita no Active Directory pela página
    # Active Directory (services/active_directory.py): mover para Maquinas
    # Desabilitadas ou excluir. Fica para sempre (é auditoria).
    """
    CREATE TABLE ad_registro (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        quando     TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        usuario    TEXT NOT NULL,
        acao       TEXT NOT NULL,
        maquina    TEXT NOT NULL,
        dn         TEXT NOT NULL,
        ok         INTEGER NOT NULL,
        detalhe    TEXT NOT NULL DEFAULT ''
    )
    """,
]

_init_lock = threading.Lock()
_inicializado = False


def _abrir() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: transacoes explicitas (BEGIN/COMMIT) em transacao().
    # timeout: espera ate 10 s se o outro processo estiver gravando.
    con = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


@contextmanager
def transacao():
    """Conexao dentro de UMA transacao: commit no fim, rollback se der erro.

    BEGIN IMMEDIATE reserva a escrita ja na entrada — dois processos fazendo
    ler-e-regravar ao mesmo tempo esperam um pelo outro em vez de um perder
    a gravacao do outro.
    """
    _garantir_inicializado()
    con = _abrir()
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
    finally:
        con.close()


@contextmanager
def leitura():
    """Conexao para VARIAS consultas que precisam ver o mesmo instante do
    banco (ex.: cabecalho + linhas de um checkpoint), sem travar a escrita."""
    _garantir_inicializado()
    con = _abrir()
    try:
        con.execute("BEGIN")
        try:
            yield con
        finally:
            con.execute("ROLLBACK")
    finally:
        con.close()


def consultar(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    """Leitura simples, fora de transacao de escrita."""
    _garantir_inicializado()
    con = _abrir()
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


# --------------------------------------------------------------------------- #
# Inicializacao: esquema + importacao dos JSONs antigos
# --------------------------------------------------------------------------- #

def _garantir_inicializado() -> None:
    global _inicializado
    if _inicializado:
        return
    with _init_lock:
        if _inicializado:
            return
        con = _abrir()
        try:
            # IMMEDIATE: se bot e UI subirem juntos, so um aplica o esquema e
            # importa os JSONs; o outro espera e depois ve tudo pronto.
            con.execute("BEGIN IMMEDIATE")
            try:
                _aplicar_esquema(con)
                renomear = _importar_jsons(con) + _importar_checkpoints(con)
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        finally:
            con.close()
        # So renomeia DEPOIS do commit: se algo falhar antes, o JSON continua
        # no lugar e a importacao e refeita na proxima subida.
        for p in renomear:
            try:
                p.replace(p.with_name(p.name + ".migrado"))
            except OSError:
                pass  # ja registrado em migracoes_json; nao sera relido
        _inicializado = True


def _aplicar_esquema(con: sqlite3.Connection) -> None:
    versao = con.execute("PRAGMA user_version").fetchone()[0]
    for i, script in enumerate(_ESQUEMA[versao:], start=versao + 1):
        for comando in script.split(";"):
            if comando.strip():
                con.execute(comando)
        con.execute(f"PRAGMA user_version = {i}")


def _ler_json(p: Path):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def _importar_jsons(con: sqlite3.Connection) -> list[Path]:
    """Importa cada JSON ainda nao migrado. Devolve os arquivos a renomear."""
    importadores = {
        "usuarios_bot.json": _imp_usuarios,
        "credencial_bot.json": _imp_credenciais,
        "kb_configs.json": _imp_kb,
        "agenda_bot.json": _imp_agenda,
        "credenciais.json": _imp_credenciais_app,
    }
    renomear = []
    for nome, importar in importadores.items():
        if con.execute("SELECT 1 FROM migracoes_json WHERE nome = ?",
                       (nome,)).fetchone():
            continue
        p = DATA_DIR / nome
        if p.exists():
            dados = _ler_json(p)
            if dados is None:
                # Ilegivel: NAO marca como migrado nem renomeia — o arquivo
                # fica para alguem olhar, e a proxima subida tenta de novo.
                continue
            importar(con, dados)
            renomear.append(p)
        con.execute("INSERT INTO migracoes_json (nome) VALUES (?)", (nome,))
    return renomear


def _imp_usuarios(con, dados: dict) -> None:
    for chat_id, nome in dados.items():
        con.execute("INSERT OR REPLACE INTO bot_usuarios VALUES (?, ?)",
                    (str(chat_id), nome))


# chat_id do Miguel — dono da credencial unica do formato antigo (ver
# credencial_servico.py). Repetido aqui porque o JSON ainda pode estar nesse
# formato numa maquina que nunca rodou a migracao de 2026-08-26.
_CHAT_ID_CREDENCIAL_ANTIGA = "1070692564"


def _imp_credenciais(con, dados: dict) -> None:
    if "matricula" in dados:
        dados = {_CHAT_ID_CREDENCIAL_ANTIGA: dados["matricula"]}
    for chat_id, matricula in dados.items():
        con.execute("INSERT OR REPLACE INTO bot_credenciais VALUES (?, ?)",
                    (str(chat_id), matricula))


def _imp_kb(con, dados: list) -> None:
    for e in dados:
        con.execute("INSERT INTO kb_bases (keyword, nome_artigo) VALUES (?, ?)",
                    (e["keyword"], e["nome_artigo"]))


def _imp_agenda(con, dados: list) -> None:
    for i in dados:
        con.execute(
            "INSERT OR IGNORE INTO tarefas (id, tipo, chat_id, quem, dados, "
            "executar_em, executar_em_label, status, detalhe) "
            "VALUES (?, 'atendimento', ?, ?, ?, ?, ?, ?, ?)",
            (i["id"], i["chat_id"], i["quem"],
             json.dumps({"chamado": i["chamado"]}, ensure_ascii=False),
             i["quando_ts"], i["quando_label"], i["status"], i.get("detalhe", "")))


def _imp_credenciais_app(con, dados: dict) -> None:
    if dados.get("matricula"):
        con.execute("INSERT OR REPLACE INTO app_config VALUES ('matricula', ?)",
                    (dados["matricula"],))


def _importar_checkpoints(con: sqlite3.Connection) -> list[Path]:
    """Importa os checkpoints JSON que ainda estiverem em data/checkpoints/.

    Diferente dos outros JSONs, roda a CADA subida (nao usa migracoes_json):
    sao muitos arquivos, e o que ja foi importado virou .migrado e nao casa
    mais com o glob. Checkpoint ILEGIVEL nao e importado nem renomeado — fica
    no lugar, e `checkpoint.esta_corrompido` continua barrando o fluxo, como
    antes (importar como "nao existe" faria o fluxo RECRIAR os filhos).
    """
    if not CHECKPOINTS_DIR.exists():
        return []
    arquivos = [p for p in CHECKPOINTS_DIR.glob("*/*.json")
                if not p.name.endswith(".tmp.json")]
    # Formato de antes de 17/09: JSON solto direto em checkpoints/.
    arquivos += [p for p in CHECKPOINTS_DIR.glob("*.json")
                 if not p.name.endswith(".tmp.json")]
    renomear = []
    for p in arquivos:
        dados = _ler_json(p)
        if not isinstance(dados, dict) or "linhas" not in dados:
            continue
        chave = dados.get("numero_chamado") or p.stem
        if con.execute("SELECT 1 FROM checkpoints WHERE chave = ?",
                       (chave,)).fetchone():
            continue  # o banco ja manda nesta chave; o arquivo fica como esta
        linhas = dados.get("linhas", [])
        fluxo = ("desmembramento_bc" if chave.startswith("bc_") else
                 "requisicao" if chave.startswith("req_") else "desmembramento")
        cid = con.execute(
            "INSERT INTO checkpoints (chave, fluxo, total, criado_em, "
            "atualizado_em, concluido) VALUES (?, ?, ?, ?, ?, ?)",
            (chave, fluxo, dados.get("total", len(linhas)), dados.get("criado_em", ""),
             dados.get("atualizado_em", ""), int(bool(dados.get("concluido"))))
        ).lastrowid
        for l in linhas:
            extra = {k: v for k, v in l.items()
                     if k not in ("index", "status", "numero_filho")}
            con.execute(
                "INSERT INTO checkpoint_linhas (checkpoint_id, idx, status, "
                "numero_filho, extra) VALUES (?, ?, ?, ?, ?)",
                (cid, l["index"], l["status"], l.get("numero_filho", ""),
                 json.dumps(extra, ensure_ascii=False)))
        renomear.append(p)
    return renomear
