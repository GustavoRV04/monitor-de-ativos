# Monitor de Ativos

Sistema que centraliza e monitora os ativos de rede, informando se estão
online ou offline e mostrando o ping dos mesmos. A branch de produção é a
**`Linux`**, hospedada no mini PC da empresa. A branch **`Windows`** é a
mesma lógica adaptada para teste local no Windows (ver
`COMO-RODAR-WINDOWS.txt` e `iniciar-windows.bat`); o tutorial de
atualização/implantação no Linux está em `COMO-RODAR.txt`.

## Páginas

- `/` — painel geral, por estado e unidade
- `/offline` — somente equipamentos offline, em uma coluna com fonte
  grande para a TV da sala, com comentário da equipe por equipamento
  (ex.: quem está tratando e qual é o problema), visível para todos.
  Para as duas TVs: `/offline?tipo=SW` (switches) e
  `/offline?tipo=RA` (roteadores); a lista rola sozinha quando não
  cabe na tela. Equipamentos que já não existem podem ser excluídos
  do monitoramento pelo botão **Excluir** da linha (com motivo e autor
  registrados em `data/excluidos.json`); eles param de ser pingados e
  podem ser restaurados na seção "Excluídos do monitoramento".
- `/circuitos` — circuitos
- `/circuitos-criticos` — circuitos degradados/indisponíveis
- `/monitor` — ping detalhado de um host

## Como rodar (Linux)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 python/api.py
```

Ao subir, a API já inicia em segundo plano o ciclo de ping dos equipamentos
(`python/pingar.py`) e o monitoramento de circuitos
(`python/monitorar_circuitos.py`).

## Configuração por variáveis de ambiente

| Variável | Padrão | Uso |
| --- | --- | --- |
| `MONITOR_HOST` | `10.68.14.22` | IP em que a API escuta |
| `MONITOR_PORT` | `5000` | Porta da API |
| `MONITOR_PING_INTERVALO_SEGUNDOS` | `60` | Espera entre o fim de um ciclo de ping dos equipamentos e o início do próximo (mínimo 15) |
| `MONITOR_PING_TENTATIVAS` | `4` | Tentativas de ping antes de marcar offline (1 a 10); quem responde na primeira encerra, as extras só confirmam falha e evitam falso offline por perda momentânea |
| `MONITOR_PING_WORKERS` | `30` | Pings de equipamentos em paralelo por ciclo (máximo 200); subir com cautela, observando CPU e DNS do mini PC |

Exemplo:

```bash
MONITOR_HOST=0.0.0.0 MONITOR_PING_INTERVALO_SEGUNDOS=60 python3 python/api.py
```

## Tempo offline

Cada ciclo grava em `data/resultado_ping.json`, para cada equipamento:

- `offline_desde` — primeira detecção da queda atual (preservado entre
  ciclos e reinícios, enquanto o arquivo existir; `null` se online)
- `ultimo_online_em` — última verificação em que o equipamento respondeu
- `ultima_verificacao` — verificação mais recente

A precisão do `offline_desde` é a do ciclo de ping: é quando a queda foi
detectada, não necessariamente o segundo exato em que o equipamento caiu.
Para equipamentos que já estavam offline antes desse campo existir, o
início é recuperado do evento de queda em `data/eventos.json`; sem evento,
a página mostra a última verificação sinalizada como primeira detecção
registrada.

O log de cada ciclo mostra a duração total e os workers usados, para medir
no mini PC quanto tempo a validação de todos os switches e roteadores está
levando e ajustar `MONITOR_PING_WORKERS`/intervalo com base nisso.

A página `/offline` consome `GET /api/offline`, que devolve só os
equipamentos offline (sem o histórico de latência de todos os ativos),
já ordenados pelo maior tempo fora, com o total de unidades afetadas e a
idade dos dados.
