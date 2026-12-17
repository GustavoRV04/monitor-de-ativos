"""Comando de ping no formato de cada sistema operacional.

A lógica de monitoramento é a mesma nas branches Linux e Windows; só a
sintaxe do ping muda:

- Windows: ping -n <qtd> -w <timeout em ms> [-f -l 1472] <host>
- Linux:   ping -c <qtd> -W <timeout em s>  [-M do -s 1472] <host>
"""

import math
import subprocess
import sys

IS_WINDOWS = sys.platform.startswith("win")


def comando_ping(host, quantidade=1, timeout_ms=2000, mtu=False, windows=None):
    if windows is None:
        windows = IS_WINDOWS

    if windows:
        comando = ["ping", "-n", str(quantidade), "-w", str(timeout_ms)]
        if mtu:
            comando += ["-f", "-l", "1472"]
    else:
        timeout_s = max(1, math.ceil(timeout_ms / 1000))
        comando = ["ping", "-c", str(quantidade), "-W", str(timeout_s)]
        if mtu:
            comando += ["-M", "do", "-s", "1472"]

    comando.append(str(host))
    return comando


def kwargs_ping():
    """Opções do subprocess para capturar a saída do ping sem janela extra."""
    kwargs = {
        "capture_output": True,
        "text": True,
        # O ping do Windows em português sai em cp850 ("tempo limite da
        # solicitação esgotado"); sem isso a leitura pode quebrar ou
        # perder os acentos que a detecção de timeout procura.
        "encoding": "cp850" if IS_WINDOWS else "utf-8",
        "errors": "ignore",
    }
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


def ping_respondeu(saida, returncode):
    """True só se houve resposta de verdade do host.

    No Windows, "Reply from <gateway>: Destination host unreachable"
    pode vir com código de saída 0, então returncode sozinho não basta:
    resposta de verdade traz TTL.
    """
    texto = (saida or "").lower()
    if "ttl=" not in texto:
        return False
    falhas = (
        "destination host unreachable",
        "host unreachable",
        "destino inacess",
        "destino inalcan",
        "request timed out",
        "tempo limite",
        "esgotado o tempo",
    )
    if any(falha in texto for falha in falhas):
        return False
    return returncode == 0
