import json
import re
import subprocess
import socket
import time
import os
import tempfile

from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

from ping_cmd import comando_ping, kwargs_ping, ping_respondeu

BASE_DIR = Path(__file__).resolve().parent.parent
ARQ_RESULTADO = (
    BASE_DIR /
    "data" /
    "resultado_ping.json"
)

ARQ_EVENTOS = (
    BASE_DIR /
    "data" /
    "eventos.json"
)

ARQ_HISTORICO = (
    BASE_DIR /
    "data" /
    "historico_ping.json"
)

with open(
    BASE_DIR / "data" / "inventario.json",
    "r",
    encoding="utf-8"
) as f:
    ativos = json.load(f)

# Equipamentos excluidos pela equipe na pagina /offline (ex.: ja nao
# existem) saem do ciclo: nao sao pingados nem aparecem nos resultados.
try:
    with open(BASE_DIR / "data" / "excluidos.json", "r", encoding="utf-8") as f:
        _excluidos = json.load(f)
    if not isinstance(_excluidos, dict):
        _excluidos = {}
except Exception:
    _excluidos = {}

if _excluidos:
    _antes = len(ativos)
    ativos = [a for a in ativos if a.get("host") not in _excluidos]
    print(f"Excluidos do monitoramento: {_antes - len(ativos)} equipamento(s)")

resultado_anterior = []

if ARQ_RESULTADO.exists():

    try:

        with open(
            ARQ_RESULTADO,
            "r",
            encoding="utf-8"
        ) as f:

            resultado_anterior = json.load(f)

    except Exception:

        resultado_anterior = []

historicos = {}

if ARQ_HISTORICO.exists():

    try:

        with open(
            ARQ_HISTORICO,
            "r",
            encoding="utf-8"
        ) as f:

            historicos = json.load(f)

    except Exception:

        historicos = {}


mapa_anterior = {
    x.get("host"): x
    for x in resultado_anterior
    if x.get("host")
}


def escrever_json_atomico(caminho, dados):
    """Escreve sem deixar a API/pagina ler um JSON pela metade."""
    caminho = Path(caminho)
    fd, temporario = tempfile.mkstemp(
        dir=str(caminho.parent),
        prefix=f".{caminho.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dados, f, indent=4, ensure_ascii=False)
        # No Windows, substituir arquivo que a API esta lendo pode dar
        # PermissionError por um instante; tentar de novo algumas vezes.
        for tentativa in range(10):
            try:
                os.replace(temporario, caminho)
                break
            except PermissionError:
                if tentativa == 9:
                    raise
                time.sleep(0.2)
    except Exception:
        try:
            os.unlink(temporario)
        except Exception:
            pass
        raise


# Recupera o inicio da queda dos eventos ja registrados. Isso evita que,
# na primeira execucao apos esta adaptacao, todos os equipamentos que ja
# estavam offline passem a contar o tempo do zero.
offline_desde_eventos = {}

if ARQ_EVENTOS.exists():
    try:
        with open(ARQ_EVENTOS, "r", encoding="utf-8") as f:
            for evento in json.load(f):
                host_evento = evento.get("host")
                if not host_evento:
                    continue
                if evento.get("status_novo") == "OFFLINE" and evento.get("hora"):
                    offline_desde_eventos[host_evento] = evento["hora"]
                elif evento.get("status_novo") == "ONLINE":
                    offline_desde_eventos.pop(host_evento, None)
    except Exception:
        offline_desde_eventos = {}


def campos_de_tempo(host, online, agora_str):
    """Mantem desde quando o equipamento esta offline entre ciclos.

    O instante guardado e o da primeira deteccao da queda (a precisao e a
    do ciclo de ping), nao necessariamente o segundo exato em que caiu.
    """
    anterior = mapa_anterior.get(host) or {}

    if online:
        return {
            "offline_desde": None,
            "ultimo_online_em": agora_str,
        }

    if anterior.get("status") == "OFFLINE" and anterior.get("offline_desde"):
        offline_desde = anterior["offline_desde"]
    elif anterior.get("status") == "OFFLINE" and host in offline_desde_eventos:
        offline_desde = offline_desde_eventos[host]
    else:
        offline_desde = agora_str

    ultimo_online_em = anterior.get("ultimo_online_em")
    if not ultimo_online_em and anterior.get("status") == "ONLINE":
        ultimo_online_em = anterior.get("ultima_verificacao")

    return {
        "offline_desde": offline_desde,
        "ultimo_online_em": ultimo_online_em,
    }




def testar(ativo):
    host = ativo.get("host")

    # Tentativas antes de marcar offline. Quem responde no primeiro ping
    # encerra na hora; as tentativas extras so acontecem para quem falhou,
    # espacadas para uma perda momentanea de pacote nao virar falso
    # offline (caso real: roteador online apareceu na lista). Qualquer
    # resposta nas tentativas conta como online. Ajustavel sem mexer no
    # codigo: MONITOR_PING_TENTATIVAS (padrao 4, entre 1 e 10).
    try:
        PRECISION_COUNT = int(os.environ.get("MONITOR_PING_TENTATIVAS", "4"))
    except ValueError:
        PRECISION_COUNT = 4
    PRECISION_COUNT = max(1, min(10, PRECISION_COUNT))
    try:
        def run_ping_once():

            try:

                return subprocess.run(
                    comando_ping(host, quantidade=1, timeout_ms=2000),
                    timeout=3,
                    **kwargs_ping()
                )

            except subprocess.TimeoutExpired:

                class PingTimeout:
                    stdout = ""
                    returncode = 1

            return PingTimeout()

        successes = 0
        tentativas = 0
        latencias = []
        ttls = []
        success_flag = False

        for i in range(PRECISION_COUNT):
            tentativas += 1
            resultado = run_ping_once()
            saida = resultado.stdout or ""
            out_l = saida.lower()
            # heuristics for success / timeout (supports PT-BR and EN)
            timeout_msgs = [
                r"request timed out",
                r"esgotado o tempo limite",
                r"destination host unreachable",
                r"host unreachable",
                r"destino inalcançavel",
            ]
            is_timeout = any(re.search(p, out_l) for p in timeout_msgs)

            m = re.search(r"(?:time|tempo)[=<>\s]*<?\s*(\d+(?:\.\d+)?)\s*ms",out_l)

            if not m:
                m = re.search(r"(\d+)\s*ms", out_l)
            if m:
                try:
                    lat = float(m.group(1))
                    latencias.append(lat)
                    match_ttl = re.search(r"ttl=(\d+)", out_l, re.IGNORECASE)
                    if match_ttl:
                        try:
                            ttls.append(int(match_ttl.group(1)))
                        except Exception:
                            pass
                except Exception:
                    pass

            if ping_respondeu(saida, resultado.returncode):
                successes += 1
                success_flag = True
                # Ja respondeu: nao precisa das outras tentativas. Elas
                # ficam apenas para confirmar uma falha e evitar falso
                # offline por perda momentanea de pacote.
                break


            # Pausa entre tentativas: espalha as verificacoes no tempo
            # para nao cair todas no mesmo instante de perda.
            if i < PRECISION_COUNT - 1:
                time.sleep(0.5)

        # decide by majority
        needed = (PRECISION_COUNT // 2) + 1
        online = successes >= 1
        

        # compute average latency from successful samples
        latencia = None
        ttl = None
        if latencias:
            latencia = int(sum(latencias) / len(latencias))
        avg = None
        minimo = None
        maximo = None

        if latencias:
            avg = int(sum(latencias) / len(latencias))

            minimo = min(latencias)
            maximo = max(latencias)

        saude = "ONLINE"
        
        if not online: saude = "OFFLINE"
        
        elif latencia and latencia > 150: saude = "WARNING"
        
        elif tentativas and (((tentativas - successes) / tentativas) * 100) > 10: saude = "WARNING"

        if ttls:
            ttl = ttls[0]

        historico = historicos.get(
            host,
            []
        )

        if latencia is not None:

            historico.append(
                latencia
        )

        historico = historico[-30:]

        historicos[host] = historico

        agora_str = datetime.now().strftime(
            "%d/%m/%Y %H:%M:%S"
        )

        return {

        "equipamento":
            ativo.get("equipamento"),

        "tipo":
            ativo.get("tipo"),

        "host":
            host,

        "estado":
            ativo.get("estado"),

        "unidade":
            ativo.get("unidade"),

        "status":
            (
                "ONLINE"
                if online
                else "OFFLINE"
            ),

        "saude":
            saude,

        "latencia":
            latencia,

        "historico":
            historico,

        "ttl":
            ttl,

        "avg":
            avg,

        "min":
            minimo,

        "max":
            maximo,

        "perda":
            round(
                (
                    (tentativas - successes)
                    / tentativas
                ) * 100,
                2
            ),

        "via":
            (
                "icmp"
                if success_flag
                else "unknown"
            ),

        "ultima_verificacao": agora_str,

        **campos_de_tempo(host, online, agora_str)

}
    except Exception as erro:

        print(
            f"ERRO HOST {host}: {erro}"
        )

        agora_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        return {
            "equipamento": ativo.get("equipamento"),
            "tipo": ativo.get("tipo"),
            "host": host,
            "estado": ativo.get("estado"),
            "unidade": ativo.get("unidade"),
            "status": "OFFLINE",
            "latencia": None,
            "ttl": None,
            "via": "error",
            "ultima_verificacao": agora_str,
            **campos_de_tempo(host, False, agora_str)
    }


# Paralelismo do ciclo de status. O padrao mantem os 30 de antes; no mini
# PC da para testar valores maiores (ex.: 60) sem mexer no codigo, de olho
# em CPU e no DNS, ja que os hosts sao FQDNs resolvidos a cada ping.
try:
    WORKERS = int(os.environ.get("MONITOR_PING_WORKERS", "30"))
except ValueError:
    WORKERS = 30
WORKERS = max(1, min(WORKERS, 200))

inicio_ciclo = time.time()

with ThreadPoolExecutor(
    max_workers=WORKERS
) as executor:

    resultados = list(
        executor.map(
            testar,
            ativos
        )
    )

eventos = []

for atual in resultados:

    anterior = mapa_anterior.get(
        atual["host"]
    )

    if not anterior:
        continue

    status_anterior = anterior.get(
        "status"
    )

    status_atual = atual.get(
        "status"
    )

    saude_anterior = anterior.get(
    "saude",
    status_anterior
    )

    saude_atual = atual.get(
        "saude",
        status_atual
    )

    if (
        status_anterior != status_atual
        or
        saude_anterior != saude_atual
    ):

        eventos.append({

            "host": atual["host"],

            "equipamento":
                atual["equipamento"],

            "estado":
                atual["estado"],

            "unidade":
                atual["unidade"],

            "status_anterior":
                status_anterior,

            "status_novo":
                status_atual,

            "saude_anterior":
                saude_anterior,

            "saude_nova":
                saude_atual,

            "hora":
                datetime.now().strftime(
                    "%d/%m/%Y %H:%M:%S"
                )

    })


escrever_json_atomico(ARQ_RESULTADO, resultados)

escrever_json_atomico(ARQ_HISTORICO, historicos)

eventos_existentes = []

if ARQ_EVENTOS.exists():

    try:

        with open(
            ARQ_EVENTOS,
            "r",
            encoding="utf-8"
        ) as f:

            eventos_existentes = json.load(f)

    except Exception:

        eventos_existentes = []


eventos_existentes.extend(
    eventos
)

eventos_existentes = (
    eventos_existentes[-500:]
)


escrever_json_atomico(ARQ_EVENTOS, eventos_existentes)

# cleanup temp files left in data folder
try:
    now = time.time()
    for p in (BASE_DIR / 'data').iterdir():
        if p.is_file() and p.name.startswith('tmp'):
            try:
                # more aggressive: remove tmp files older than 60 seconds
                if now - p.stat().st_mtime > 60:
                    # respect monitor lock: don't delete tmp files belonging to the active monitor
                    try:
                        lock_path = BASE_DIR / 'data' / 'monitor.lock'
                        if lock_path.exists():
                            import json as _json
                            lj = _json.load(open(lock_path, 'r', encoding='utf-8'))
                            lhost = lj.get('host')
                            if lhost:
                                prefix = f"tmp_monitor_{re.sub(r'[^A-Za-z0-9_-]', '_', lhost)}_"
                                if p.name.startswith(prefix):
                                    continue
                    except Exception:
                        pass
                    p.unlink()
            except Exception:
                pass
except Exception:
    pass


online = len(
    [x for x in resultados
     if x["status"] == "ONLINE"]
)

offline = len(
    [x for x in resultados
     if x["status"] == "OFFLINE"]
)

print()
print("ONLINE :", online)
print("OFFLINE:", offline)
print(
    "Ciclo de ping:",
    round(time.time() - inicio_ciclo, 1),
    "s | workers:",
    WORKERS,
    "| ativos:",
    len(resultados)
)
print()
print("resultado_ping.json atualizado")
