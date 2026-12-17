// Página de equipamentos offline: só quem precisa de apoio, agrupado por
// unidade e com o tempo fora calculado a partir de offline_desde.
let dadosOffline = null;
let carregandoOffline = false;

function escaparHtml(valor) {
    return String(valor ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#039;");
}

function normalizar(valor) {
    return String(valor ?? "")
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .toLowerCase();
}

// Aceita o formato usado pelo restante do sistema (dd/mm/aaaa hh:mm:ss)
// e ISO, caso o backend passe a gravar assim no futuro.
function parseData(valor) {
    if (!valor) return null;
    const texto = String(valor).trim();
    const br = texto.match(/^(\d{2})\/(\d{2})\/(\d{4})(?:[ ](\d{2}):(\d{2})(?::(\d{2}))?)?$/);
    if (br) {
        return new Date(
            Number(br[3]), Number(br[2]) - 1, Number(br[1]),
            Number(br[4] || 0), Number(br[5] || 0), Number(br[6] || 0)
        );
    }
    const data = new Date(texto);
    return Number.isNaN(data.getTime()) ? null : data;
}

function duracaoSegundos(item) {
    const desde = parseData(item.offline_desde);
    if (desde) return Math.max(0, Math.floor((Date.now() - desde.getTime()) / 1000));
    return item.duracao_segundos ?? 0;
}

function formatarDuracao(segundos) {
    segundos = Math.max(0, Math.floor(segundos || 0));
    if (segundos < 60) return "menos de 1 min";
    const minutos = Math.floor(segundos / 60);
    if (minutos < 60) return `${minutos} min`;
    const horas = Math.floor(minutos / 60);
    const restoMin = minutos % 60;
    if (horas < 24) return restoMin ? `${horas}h ${restoMin}min` : `${horas}h`;
    const dias = Math.floor(horas / 24);
    const restoHoras = horas % 24;
    return restoHoras ? `${dias}d ${restoHoras}h` : `${dias}d`;
}

function formatarDataCurta(valor) {
    const data = parseData(valor);
    if (!data) return valor || "—";
    const hoje = new Date();
    const mesmoDia = data.toDateString() === hoje.toDateString();
    const hora = data.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
    if (mesmoDia) return `hoje às ${hora}`;
    return `${data.toLocaleDateString("pt-BR")} às ${hora}`;
}

async function carregarOffline() {
    if (carregandoOffline) return;
    carregandoOffline = true;
    try {
        const resposta = await fetch("/api/offline", { cache: "no-store" });
        const dados = await resposta.json();
        if (!resposta.ok) {
            throw new Error(dados.mensagem || "Não foi possível carregar os equipamentos offline.");
        }
        dadosOffline = dados;
        popularEstados();
        renderizarOffline();
        document.getElementById("atualizadoEm").textContent =
            `Atualizado às ${new Date().toLocaleTimeString("pt-BR")}`;
    } catch (erro) {
        console.error(erro);
        const aviso = document.getElementById("avisoDados");
        aviso.hidden = false;
        aviso.textContent = dadosOffline
            ? `Falha ao atualizar agora (${erro.message}). Mostrando os últimos dados carregados.`
            : erro.message;
        if (!dadosOffline) {
            document.getElementById("listaOffline").innerHTML =
                `<div class="estado-vazio">${escaparHtml(erro.message)}</div>`;
        }
    } finally {
        carregandoOffline = false;
    }
}

function popularEstados() {
    const select = document.getElementById("filtroEstado");
    const selecionado = select.value;
    const estados = [...new Set((dadosOffline?.equipamentos || []).map(x => x.estado).filter(Boolean))].sort();
    select.innerHTML = `<option value="">Todos os estados</option>` +
        estados.map(estado =>
            `<option value="${escaparHtml(estado)}">${escaparHtml(estado)}</option>`
        ).join("");
    if (estados.includes(selecionado)) select.value = selecionado;
}

function equipamentosFiltrados() {
    const termo = normalizar(document.getElementById("buscaOffline").value.trim());
    const estado = document.getElementById("filtroEstado").value;
    const tempoMinimo = Number(document.getElementById("filtroTempo").value || 0);

    return (dadosOffline?.equipamentos || []).filter(item => {
        if (estado && item.estado !== estado) return false;
        if (duracaoSegundos(item) < tempoMinimo) return false;
        if (!termo) return true;
        return normalizar(`${item.estado} ${item.unidade} ${item.equipamento} ${item.host}`).includes(termo);
    });
}

function renderizarOffline() {
    if (!dadosOffline) return;

    const todos = dadosOffline.equipamentos || [];
    document.getElementById("totalOffline").textContent = dadosOffline.total_offline ?? todos.length;
    document.getElementById("unidadesAfetadas").textContent = dadosOffline.unidades_afetadas ?? 0;
    document.getElementById("ultimaVerificacao").textContent =
        formatarDataCurta(dadosOffline.ultima_atualizacao);

    const idade = dadosOffline.idade_dados_segundos;
    document.getElementById("idadeDados").textContent =
        idade == null ? "" : `há ${formatarDuracao(idade)}`;

    const aviso = document.getElementById("avisoDados");
    if (idade != null && idade > 600) {
        aviso.hidden = false;
        aviso.textContent =
            `⚠️ Os dados são da última verificação, há ${formatarDuracao(idade)}. ` +
            "O ciclo de ping pode estar parado ou demorando mais que o normal no mini PC.";
    } else {
        aviso.hidden = true;
    }

    if (todos.length) {
        const pior = [...todos].sort((a, b) => duracaoSegundos(b) - duracaoSegundos(a))[0];
        document.getElementById("maiorTempo").textContent = formatarDuracao(duracaoSegundos(pior));
        document.getElementById("maiorTempoDetalhe").textContent =
            `${pior.unidade || ""} · ${pior.equipamento || ""}`;
    } else {
        document.getElementById("maiorTempo").textContent = "—";
        document.getElementById("maiorTempoDetalhe").textContent = "";
    }

    const filtrados = equipamentosFiltrados();
    const unidadesFiltradas = new Set(filtrados.map(x => `${x.estado}|${x.unidade}`)).size;
    document.getElementById("resumoFiltro").textContent = todos.length
        ? `Mostrando ${filtrados.length} de ${todos.length} equipamento(s) offline em ${unidadesFiltradas} unidade(s).`
        : "";

    const lista = document.getElementById("listaOffline");
    if (!todos.length) {
        lista.innerHTML = `<div class="estado-vazio tudo-online">🟢 Nenhum equipamento offline na última verificação.</div>`;
        return;
    }
    if (!filtrados.length) {
        lista.innerHTML = `<div class="estado-vazio">Nenhum equipamento offline corresponde aos filtros.</div>`;
        return;
    }

    // Agrupa por unidade: é a unidade que precisa de apoio, não o host solto.
    const grupos = new Map();
    for (const item of filtrados) {
        const chave = `${item.estado || ""}|${item.unidade || "Sem unidade"}`;
        if (!grupos.has(chave)) {
            grupos.set(chave, { estado: item.estado, unidade: item.unidade, itens: [] });
        }
        grupos.get(chave).itens.push(item);
    }

    const ordenacao = document.getElementById("ordenacao").value;
    const gruposOrdenados = [...grupos.values()];
    for (const grupo of gruposOrdenados) {
        grupo.itens.sort((a, b) => duracaoSegundos(b) - duracaoSegundos(a));
        grupo.maiorTempo = Math.max(...grupo.itens.map(duracaoSegundos));
        grupo.menorTempo = Math.min(...grupo.itens.map(duracaoSegundos));
    }
    gruposOrdenados.sort((a, b) => {
        if (ordenacao === "unidade") {
            return `${a.estado} ${a.unidade}`.localeCompare(`${b.estado} ${b.unidade}`, "pt-BR");
        }
        if (ordenacao === "queda-recente") return a.menorTempo - b.menorTempo;
        return b.maiorTempo - a.maiorTempo;
    });

    lista.innerHTML = gruposOrdenados.map(grupo => `
        <article class="unidade-offline">
            <header>
                <h2>${escaparHtml(grupo.unidade || "Sem unidade")} <span class="estado">${escaparHtml(grupo.estado || "")}</span></h2>
                <span class="badge-offline">🔴 ${grupo.itens.length}</span>
            </header>
            ${grupo.itens.map(item => {
                // Equipamento e host costumam ser o mesmo nome: mostrar uma vez.
                const mesmoNome = normalizar(item.equipamento) === normalizar(item.host);
                const identificacao = mesmoNome
                    ? `<span class="nome">${escaparHtml(item.equipamento || item.host || "Equipamento")}</span>`
                    : `<span class="nome">${escaparHtml(item.equipamento || "Equipamento")}</span> <span class="host">${escaparHtml(item.host || "")}</span>`;
                return `
                <div class="equipamento-offline">
                    <div class="identificacao" title="${escaparHtml(item.equipamento || "")} ${escaparHtml(item.host || "")}">
                        ${identificacao}
                        <span class="desde">desde ${escaparHtml(formatarDataCurta(item.offline_desde))}${item.offline_desde_estimado ? "*" : ""}</span>
                    </div>
                    <div class="tempo-offline">
                        <span class="duracao">${escaparHtml(formatarDuracao(duracaoSegundos(item)))}</span>
                        <button type="button" data-monitorar="${escaparHtml(item.host || "")}" title="Monitorar ping deste host">ping</button>
                    </div>
                </div>`;
            }).join("")}
        </article>
    `).join("");
}

async function monitorarPingOffline(host) {
    if (!host) return;
    try {
        const resposta = await fetch(`/monitorar/${encodeURIComponent(host)}`);
        if (!resposta.ok) throw new Error(`HTTP ${resposta.status}`);
        localStorage.setItem("hostMonitorado", host);
        window.open("/monitor", "_blank");
    } catch (erro) {
        console.error(erro);
        alert("Erro ao iniciar o monitor de ping.");
    }
}

document.getElementById("listaOffline").addEventListener("click", evento => {
    const botao = evento.target.closest("[data-monitorar]");
    if (botao) monitorarPingOffline(botao.dataset.monitorar);
});

for (const id of ["buscaOffline", "filtroEstado", "filtroTempo", "ordenacao"]) {
    document.getElementById(id).addEventListener("input", renderizarOffline);
    document.getElementById(id).addEventListener("change", renderizarOffline);
}

document.getElementById("atualizarAgora").addEventListener("click", carregarOffline);

document.getElementById("telaCheia").addEventListener("click", () => {
    if (document.fullscreenElement) {
        document.exitFullscreen();
    } else {
        document.documentElement.requestFullscreen().catch(() => {});
    }
});

carregarOffline();

// Recarrega os dados a cada 30s (se ligado) e, de qualquer forma,
// recalcula os tempos exibidos a cada minuto sem precisar recarregar.
setInterval(() => {
    if (document.getElementById("autoAtualizar").checked) {
        carregarOffline();
    }
}, 30000);
setInterval(renderizarOffline, 60000);
