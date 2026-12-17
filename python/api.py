from flask import Flask, send_from_directory, request, jsonify
from flask_cors import CORS

import json
import os
import subprocess
import sys
from datetime import datetime

from ping_cmd import IS_WINDOWS, comando_ping, kwargs_ping, ping_respondeu
import time
import threading
from pathlib import Path

app = Flask(__name__)
CORS(app)

processo_ping = None
BASE_DIR = Path(__file__).resolve().parent.parent


@app.route("/")
def home():
    return send_from_directory(str(BASE_DIR / "output"), "painel.html")


@app.route("/design")
def design():
    return send_from_directory(str(BASE_DIR / "output"), "painel_design.html")


@app.route("/monitor")
def monitor():
    return send_from_directory(str(BASE_DIR / "output"), "monitor.html")


@app.route("/offline")
@app.route("/equipamentos-offline")
def offline():
    return send_from_directory(str(BASE_DIR / "output"), "offline.html")


def _parse_data(valor):
    if not valor:
        return None
    for formato in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(str(valor), formato)
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(str(valor).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _ler_json(caminho, padrao):
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return padrao


# Comentários da equipe por equipamento offline ("já sendo tratado",
# "problema é X"), visíveis nas TVs e para quem abrir a página. Ficam em
# data/comentarios.json, amarrados ao episódio de queda (offline_desde):
# se o equipamento voltar e cair de novo depois, o comentário antigo não
# reaparece na queda nova.
COMENTARIOS_PATH = BASE_DIR / "data" / "comentarios.json"
_comentarios_lock = threading.Lock()


def _carregar_comentarios():
    dados = _ler_json(COMENTARIOS_PATH, {})
    return dados if isinstance(dados, dict) else {}


def _salvar_json(caminho, dados):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(".json.tmp")
    temporario.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for tentativa in range(5):
        try:
            os.replace(temporario, caminho)
            return
        except PermissionError:
            if tentativa == 4:
                raise
            time.sleep(0.1)


def _salvar_comentarios(comentarios):
    _salvar_json(COMENTARIOS_PATH, comentarios)


# Equipamentos excluídos do monitoramento pela equipe (ex.: já não
# existem, inventário antigo). Ficam em data/excluidos.json, somem da
# página na hora, o ciclo de ping para de verificá-los e podem ser
# restaurados pela própria página se a exclusão foi engano.
EXCLUIDOS_PATH = BASE_DIR / "data" / "excluidos.json"
_excluidos_lock = threading.Lock()


def _carregar_excluidos():
    dados = _ler_json(EXCLUIDOS_PATH, {})
    return dados if isinstance(dados, dict) else {}

@app.route("/api/offline")
def api_offline():
    """Somente equipamentos offline, ja ordenados pelo maior tempo fora.

    A pagina nao precisa baixar o resultado_ping.json inteiro (que traz o
    historico de latencia de todos os ativos) a cada atualizacao.
    """
    resultados = _ler_json(BASE_DIR / "data" / "resultado_ping.json", None)
    if not isinstance(resultados, list):
        resposta = jsonify({
            "erro": "resultado_ping_indisponivel",
            "mensagem": "Ainda nao ha resultado de ping disponivel.",
            "equipamentos": [],
            "total_offline": 0,
            "total_ativos": 0,
            "unidades_afetadas": 0,
        })
        resposta.headers["Cache-Control"] = "no-store"
        return resposta, 503

    # Para dados gerados antes do campo offline_desde existir, o evento de
    # queda mais recente e a melhor referencia disponivel.
    offline_desde_eventos = {}
    for evento in _ler_json(BASE_DIR / "data" / "eventos.json", []):
        host = evento.get("host")
        if not host:
            continue
        if evento.get("status_novo") == "OFFLINE" and evento.get("hora"):
            offline_desde_eventos[host] = evento["hora"]
        elif evento.get("status_novo") == "ONLINE":
            offline_desde_eventos.pop(host, None)

    agora = datetime.now()
    comentarios = _carregar_comentarios()
    excluidos = _carregar_excluidos()
    equipamentos = []
    ultima_atualizacao = None

    for item in resultados:
        verificado_em = _parse_data(item.get("ultima_verificacao"))
        if verificado_em and (ultima_atualizacao is None or verificado_em > ultima_atualizacao):
            ultima_atualizacao = verificado_em

        if item.get("host") in excluidos:
            continue

        if item.get("status") != "OFFLINE":
            continue

        offline_desde = item.get("offline_desde") or offline_desde_eventos.get(item.get("host"))
        estimado = False
        if not offline_desde:
            # Sem historico da queda: so sabemos que ja estava offline na
            # ultima verificacao. A pagina sinaliza isso como estimativa.
            offline_desde = item.get("ultima_verificacao")
            estimado = True

        desde_dt = _parse_data(offline_desde)
        # Tipo para separar switches (SW) e roteadores (RA) nas TVs.
        # Dados antigos sem o campo: o padrao do nome identifica
        # (conferido no inventario: SW=SWITCH, RA=ROTEADOR).
        tipo = item.get("tipo")
        if not tipo:
            nome = str(item.get("equipamento") or item.get("host") or "").upper()
            tipo = "SWITCH" if "SW" in nome else "ROTEADOR" if "RA" in nome else "OUTRO"

        equipamentos.append({
            "equipamento": item.get("equipamento"),
            "tipo": tipo,
            "host": item.get("host"),
            "estado": item.get("estado"),
            "unidade": item.get("unidade"),
            "offline_desde": offline_desde,
            "offline_desde_estimado": estimado,
            "duracao_segundos": max(0, int((agora - desde_dt).total_seconds())) if desde_dt else None,
            "ultimo_online_em": item.get("ultimo_online_em"),
            "ultima_verificacao": item.get("ultima_verificacao"),
            "comentario": (
                comentarios.get(item.get("host"))
                if comentarios.get(item.get("host"), {}).get("offline_desde") in (None, offline_desde)
                else None
            ),
        })

    equipamentos.sort(key=lambda x: (
        -(x["duracao_segundos"] or 0),
        str(x.get("estado") or ""),
        str(x.get("unidade") or ""),
        str(x.get("equipamento") or ""),
    ))

    resposta = jsonify({
        "gerado_em": agora.strftime("%d/%m/%Y %H:%M:%S"),
        "ultima_atualizacao": ultima_atualizacao.strftime("%d/%m/%Y %H:%M:%S") if ultima_atualizacao else None,
        "idade_dados_segundos": max(0, int((agora - ultima_atualizacao).total_seconds())) if ultima_atualizacao else None,
        "total_ativos": len([x for x in resultados if x.get("host") not in excluidos]),
        "excluidos": sorted(
            ({"host": host, **(info if isinstance(info, dict) else {})}
             for host, info in excluidos.items()),
            key=lambda x: str(x.get("equipamento") or x.get("host") or ""),
        ),
        "total_offline": len(equipamentos),
        "unidades_afetadas": len({(x.get("estado"), x.get("unidade")) for x in equipamentos}),
        "equipamentos": equipamentos,
    })
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@app.route("/api/offline/comentario", methods=["POST"])
def api_offline_comentario():
    """Salva ou remove (texto vazio) o comentário de um equipamento offline."""
    dados = request.get_json(silent=True) or {}
    host = str(dados.get("host") or "").strip()
    texto = str(dados.get("texto") or "").strip()[:300]
    autor = str(dados.get("autor") or "").strip()[:40]
    offline_desde = dados.get("offline_desde")

    if not host:
        return jsonify({"erro": "host_obrigatorio"}), 400

    # Só aceita comentário para equipamento conhecido e offline agora,
    # para não acumular lixo de host digitado errado.
    resultados = _ler_json(BASE_DIR / "data" / "resultado_ping.json", [])
    conhecido = any(
        item.get("host") == host and item.get("status") == "OFFLINE"
        for item in resultados if isinstance(resultados, list)
    )
    if not conhecido:
        return jsonify({"erro": "equipamento_nao_offline"}), 404

    with _comentarios_lock:
        comentarios = _carregar_comentarios()
        if texto:
            comentarios[host] = {
                "texto": texto,
                "autor": autor,
                "atualizado_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                "offline_desde": offline_desde,
            }
        else:
            comentarios.pop(host, None)
        _salvar_comentarios(comentarios)

    resposta = jsonify({"ok": True, "host": host, "comentario": comentarios.get(host)})
    resposta.headers["Cache-Control"] = "no-store"
    return resposta

@app.route("/api/offline/excluir", methods=["POST"])
def api_offline_excluir():
    """Exclui um equipamento do monitoramento (ex.: já não existe)."""
    dados = request.get_json(silent=True) or {}
    host = str(dados.get("host") or "").strip()
    autor = str(dados.get("autor") or "").strip()[:40]
    motivo = str(dados.get("motivo") or "").strip()[:200]
    if not host:
        return jsonify({"erro": "host_obrigatorio"}), 400

    resultados = _ler_json(BASE_DIR / "data" / "resultado_ping.json", [])
    item = next(
        (x for x in resultados if isinstance(resultados, list) and x.get("host") == host),
        None,
    )
    if not item:
        return jsonify({"erro": "equipamento_desconhecido"}), 404

    with _excluidos_lock:
        excluidos = _carregar_excluidos()
        excluidos[host] = {
            "equipamento": item.get("equipamento"),
            "tipo": item.get("tipo"),
            "estado": item.get("estado"),
            "unidade": item.get("unidade"),
            "autor": autor,
            "motivo": motivo,
            "excluido_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        }
        _salvar_json(EXCLUIDOS_PATH, excluidos)

    # Comentário da queda atual não faz mais sentido.
    with _comentarios_lock:
        comentarios = _carregar_comentarios()
        if comentarios.pop(host, None) is not None:
            _salvar_comentarios(comentarios)

    resposta = jsonify({"ok": True, "host": host, "excluido": excluidos[host]})
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@app.route("/api/offline/restaurar", methods=["POST"])
def api_offline_restaurar():
    """Volta um equipamento excluído para o monitoramento."""
    dados = request.get_json(silent=True) or {}
    host = str(dados.get("host") or "").strip()
    if not host:
        return jsonify({"erro": "host_obrigatorio"}), 400

    with _excluidos_lock:
        excluidos = _carregar_excluidos()
        removido = excluidos.pop(host, None)
        if removido is not None:
            _salvar_json(EXCLUIDOS_PATH, excluidos)

    resposta = jsonify({"ok": True, "host": host, "restaurado": removido is not None})
    resposta.headers["Cache-Control"] = "no-store"
    return resposta

@app.route("/data/<path:arquivo>")
def data(arquivo):
    return send_from_directory(str(BASE_DIR / "data"), arquivo)

@app.route("/data/eventos")
def eventos():
    return send_from_directory(str(BASE_DIR / "data"),"eventos.json")


@app.route("/assets/<path:arquivo>")
def assets(arquivo):
    return send_from_directory(str(BASE_DIR / "assets"), arquivo)


@app.route("/multi-ping/<estado>/<path:unidade>")
@app.route("/unidade/<estado>/<path:unidade>")
def unidade_view(estado, unidade):
    return send_from_directory(str(BASE_DIR / "output"), "multi_ping.html")



@app.route("/circuitos")
def circuitos():

    return send_from_directory(
        str(BASE_DIR / "output"),
        "circuitos.html"
    )

@app.route("/circuitos-criticos")
def circuitos_criticos():

    return send_from_directory(
        str(BASE_DIR / "output"),
        "circuitos_criticos.html"
    )

@app.route(
    "/circuitos-unidade/<estado>/<path:unidade>"
)
def circuitos_unidade(
    estado,
    unidade
):

    return send_from_directory(
        str(BASE_DIR / "output"),
        "circuitos_unidade.html"
    )

@app.route("/monitorar/<host>")
def monitorar(host):

    global processo_ping

    if processo_ping:
        try:
            if processo_ping.poll() is None:
                processo_ping.terminate()
                waited = 0.0
                while waited < 2.0 and processo_ping.poll() is None:
                    time.sleep(0.1)
                    waited += 0.1
                if processo_ping.poll() is None:
                    processo_ping.kill()
        except Exception:
            try:
                processo_ping.kill()
            except Exception:
                pass

    print(f"Iniciando monitor para: {host}")

    processo_ping = subprocess.Popen(
        [
            sys.executable,
            str(BASE_DIR / "python" / "monitorar_ping.py"),
            host
        ]
    )

    print("PID:", processo_ping.pid)

    # create a monitor lock file to indicate which host is being monitored
    try:
        lock = {
            "host": host,
            "pid": processo_ping.pid,
            "started": time.time()
        }
        with open(BASE_DIR / "data" / "monitor.lock", "w", encoding="utf-8") as lf:
            import json
            json.dump(lock, lf)
    except Exception:
        pass

    return {
        "status": "ok",
        "host": host
    }
@app.route(
    "/encerrar-monitor",
    methods=["POST"]
)
def encerrar_monitor():

    global processo_ping

    try:

        ping_file = (
            BASE_DIR /
            "data" /
            "ping_detalhado.json"
        )

        if ping_file.exists():

            ping_file.unlink()

    except Exception as erro:

        print(
            f"Erro removendo ping_detalhado.json: {erro}"
        )


    if processo_ping:

        try:

            if processo_ping.poll() is None:
                processo_ping.kill()

        except Exception:
            pass

    try:

        lock_path = (
            BASE_DIR /
            "data" /
            "monitor.lock"
        )

        if lock_path.exists():
            lock_path.unlink()

    except Exception:
        pass

    print(
        "Monitor encerrado"
    )

    return {
        "status": "ok"
    }

@app.route(
    "/api/ping-manual",
    methods=["POST"]
)
def ping_manual():

    try:

        payload = request.get_json()

        host = (
            payload.get("host", "")
            .strip()
        )

        if not host:

            return jsonify({
                "erro":
                "host_vazio"
            }), 400

        resultado = subprocess.run(
            comando_ping(host, quantidade=1, timeout_ms=2000),
            timeout=3,
            **kwargs_ping()
        )

        saida = (
            resultado.stdout
            or ""
        )

        import re

        latencia = None
        ttl = None

        m = re.search(
            r"(\d+)\s*ms",
            saida,
            re.IGNORECASE
        )

        if m:

            latencia = int(
                m.group(1)
            )

        ttl_match = re.search(
            r"ttl=(\d+)",
            saida,
            re.IGNORECASE
        )

        if ttl_match:

            ttl = int(
                ttl_match.group(1)
            )

        return jsonify({

            "host":
                host,

            "status":
                "ONLINE"
                if ping_respondeu(saida, resultado.returncode)
                else "OFFLINE",

            "latencia":
                latencia,

            "ttl":
                ttl

        })

    except Exception as erro:

        return jsonify({

            "status":
                "ERROR",

            "erro":
                str(erro)

        }), 500


@app.route(
    "/api/remover_ativo",
    methods=["POST"]
)

def remover_ativo():
    import json
    from datetime import datetime

    try:

        payload = request.get_json(force=True)

        host = str(
            payload.get("host", "")
        ).strip()

        motivo = str(
            payload.get("motivo", "")
        ).strip()

        if not host:

            return jsonify({
                "erro": "host_vazio"
            }), 400

        if not motivo:

            return jsonify({
                "erro": "motivo_obrigatorio"
            }), 400

        inv_file = (
            BASE_DIR /
            "data" /
            "inventario.json"
        )

        inv_org_file = (
            BASE_DIR /
            "data" /
            "inventario_organizado.json"
        )

        desmob_file = (
            BASE_DIR /
            "data" /
            "desmobilizados.json"
        )

        with open(
            inv_file,
            "r",
            encoding="utf-8"
        ) as f:

            inventario = json.load(f)

        with open(
            inv_org_file,
            "r",
            encoding="utf-8"
        ) as f:

            inventario_org = json.load(f)

        ativo = next(
            (
                x
                for x in inventario
                if x.get("host") == host
            ),
            None
        )

        if not ativo:

            return jsonify({
                "erro": "ativo_nao_encontrado"
            }), 404

        desmobilizados = []

        if desmob_file.exists():

            try:

                with open(
                    desmob_file,
                    "r",
                    encoding="utf-8"
                ) as f:

                    desmobilizados = json.load(f)

            except Exception:

                desmobilizados = []

        desmobilizados.append({

            "host":
                ativo.get("host"),

            "equipamento":
                ativo.get("equipamento"),

            "estado":
                ativo.get("estado"),

            "unidade":
                ativo.get("unidade"),

            "motivo":
                motivo,

            "data":
                datetime.now().strftime(
                    "%d/%m/%Y %H:%M:%S"
                )

        })

        with open(
            desmob_file,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                desmobilizados,
                f,
                indent=4,
                ensure_ascii=False
            )

        inventario = [

            x

            for x in inventario

            if x.get("host") != host

        ]

        estado = ativo.get("estado")
        unidade = ativo.get("unidade")

        if (
            estado in inventario_org
            and
            unidade in inventario_org[estado]
        ):

            inventario_org[estado][unidade] = [

                x

                for x in inventario_org[estado][unidade]

                if x.get("host") != host

            ]

        with open(
            inv_file,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                inventario,
                f,
                indent=4,
                ensure_ascii=False
            )

        with open(
            inv_org_file,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                inventario_org,
                f,
                indent=4,
                ensure_ascii=False
            )

        return jsonify({

            "status": "ok",

            "host": host

        })

    except Exception as erro:

        return jsonify({

            "erro": str(erro)

        }), 500


@app.route('/api/add_asset', methods=['POST'])
def api_add_asset():
    """Add a new asset to inventario.json and inventario_organizado.json atomically."""
    try:
        payload = request.get_json(force=True)
    except Exception:
        return jsonify({"error": "invalid-json"}), 400

    required = ["estado", "unidade", "equipamento", "host"]
    for r in required:
        if r not in payload or not str(payload[r]).strip():
            return jsonify({"error": f"missing_{r}"}), 400

    estado = str(payload["estado"]).strip()
    unidade = str(payload["unidade"]).strip()
    equipamento = str(payload["equipamento"]).strip()
    host = str(payload["host"]).strip()

    data_dir = BASE_DIR / "data"
    inv_org_file = data_dir / "inventario_organizado.json"
    inv_file = data_dir / "inventario.json"

    import json, tempfile

    # load files
    try:
        with open(inv_org_file, 'r', encoding='utf-8') as f:
            inv_org = json.load(f)
    except Exception:
        inv_org = {}

    try:
        with open(inv_file, 'r', encoding='utf-8') as f:
            inv = json.load(f)
    except Exception:
        inv = []

    # check duplicate host
    if any(x.get('host') == host for x in inv):
        return jsonify({"error": "exists", "host": host}), 409

    # ensure state and unit
    if estado not in inv_org:
        inv_org[estado] = {}

    if unidade not in inv_org[estado]:
        inv_org[estado][unidade] = []

    new_entry = {
        "estado": estado,
        "unidade": unidade,
        "equipamento": equipamento,
        "host": host
    }

    inv_org[estado][unidade].append(new_entry)
    inv.append(new_entry)

    # atomic write helper
    def atomic_write(path, obj):
        s = json.dumps(obj, ensure_ascii=False, indent=4)
        tmp = None
        try:
            tf = tempfile.NamedTemporaryFile(mode='w', delete=False, encoding='utf-8', dir=str(path.parent), prefix='tmp_write_')
            tf.write(s)
            tf.flush()
            tf.close()
            tmp = Path(tf.name)
            tmp.replace(path)
            return True
        except Exception as e:
            try:
                if tmp and tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            return False

    ok1 = atomic_write(inv_org_file, inv_org)
    ok2 = atomic_write(inv_file, inv)

    if not (ok1 and ok2):
        return jsonify({"error": "write_failed"}), 500

    return jsonify({"status": "ok", "host": host}), 201

def atualizador_circuitos():

    while True:
        print(
            "[CIRCUITOS] Novo ciclo"
        )

        try:

            print(
                "Atualizando circuitos..."
            )
            inicio = time.time()

            print(
                "[CIRCUITOS] Iniciando lote..."
            )

            subprocess.run(
                [
                    sys.executable,
                    str(
                        BASE_DIR /
                        "python" /
                        "monitorar_circuitos.py"
                    )
                ],
                timeout=2100
            )

            fim = time.time()

            print(
                f"[CIRCUITOS] Lote concluído em "
                f"{round(fim-inicio,2)}s"
            )

        except Exception as erro:

            print(
                f"[CIRCUITOS] ERRO: {erro}"
            )

            time.sleep(30)

def atualizador_inventario():

    while True:

        try:

            print(
                "Atualizando inventário..."
            )

            subprocess.run(
                [
                    sys.executable,
                    str(
                        BASE_DIR /
                        "python" /
                        "pingar.py"
                    )
                ],
                timeout=900
            )


        except Exception as e:

            print(e)

        # Intervalo entre o fim de um ciclo e o inicio do proximo.
        # Padrao de 60s para a pagina de offline ficar perto do tempo
        # real; ajuste no mini PC com MONITOR_PING_INTERVALO_SEGUNDOS.
        try:
            intervalo = int(os.environ.get("MONITOR_PING_INTERVALO_SEGUNDOS", "60"))
        except ValueError:
            intervalo = 60
        time.sleep(max(15, intervalo))

if __name__ == "__main__":

    threading.Thread(
    target=atualizador_inventario,
    daemon=True
    ).start()

    threading.Thread(
    target=atualizador_circuitos,
    daemon=True
    ).start()

    app.run(
        # No Windows (teste local) escuta so na propria maquina;
        # no Linux (mini PC) mantem o IP da empresa. MONITOR_HOST
        # sobrescreve nos dois casos (ex.: 0.0.0.0 para a rede local).
        host=os.environ.get(
            "MONITOR_HOST",
            "127.0.0.1" if IS_WINDOWS else "10.68.14.22"
        ),
        port=int(os.environ.get("MONITOR_PORT", "5000")),
        threaded=True
    )


