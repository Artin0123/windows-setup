const form = document.getElementById("configForm");
const endpointInput = document.getElementById("endpoint");
const apiKeyInput = document.getElementById("apiKey");
const modelInput = document.getElementById("model");
const promptInput = document.getElementById("promptTemplate");
const configPathEl = document.getElementById("configPath");
const statusBox = document.getElementById("statusBox");

const toggleKeyBtn = document.getElementById("toggleKeyBtn");
const eyeIconShow = document.getElementById("eyeIconShow");
const eyeIconHide = document.getElementById("eyeIconHide");
const resetPromptBtn = document.getElementById("resetPromptBtn");
const testBtn = document.getElementById("testBtn");
const saveBtn = document.getElementById("saveBtn");
const shutdownBtn = document.getElementById("shutdownBtn");

let defaultPrompt = "";

function showStatus(message, isOk) {
    statusBox.textContent = message;
    statusBox.className = `status ${isOk ? "ok" : "error"}`;
}

function getFormPayload() {
    return {
        endpoint: endpointInput.value.trim(),
        api_key: apiKeyInput.value.trim(),
        model: modelInput.value.trim(),
        prompt_template: promptInput.value,
    };
}

async function parseJsonResponse(res) {
    const text = await res.text();
    let data = null;
    try {
        data = text ? JSON.parse(text) : {};
    } catch {
        throw new Error(`HTTP ${res.status}`);
    }
    if (!res.ok) {
        throw new Error(data.message || `HTTP ${res.status}`);
    }
    return data;
}

async function loadInitialConfig() {
    try {
        const res = await fetch("/api/config");
        const data = await parseJsonResponse(res);
        const cfg = data.config || {};
        endpointInput.value = cfg.endpoint || "";
        apiKeyInput.value = cfg.api_key || "";
        modelInput.value = cfg.model || "";
        promptInput.value = cfg.prompt_template || "";
        defaultPrompt = data.default_prompt || "";
        configPathEl.textContent = data.config_path || "";
    } catch (err) {
        showStatus(`載入設定失敗：${err.message}`, false);
    }
}

toggleKeyBtn.addEventListener("click", () => {
    const isPassword = apiKeyInput.type === "password";
    apiKeyInput.type = isPassword ? "text" : "password";
    eyeIconShow.classList.toggle("hidden", isPassword);
    eyeIconHide.classList.toggle("hidden", !isPassword);
    const label = isPassword ? "隱藏 API Key" : "顯示 API Key";
    toggleKeyBtn.setAttribute("aria-label", label);
    toggleKeyBtn.setAttribute("title", label);
});

resetPromptBtn.addEventListener("click", () => {
    if (defaultPrompt) {
        promptInput.value = defaultPrompt;
        showStatus("已套用預設提示詞模版（記得按下「儲存設定」才會寫入檔案）。", true);
    }
});

form.addEventListener("submit", async (e) => {
    e.preventDefault();
    saveBtn.disabled = true;
    try {
        const res = await fetch("/api/config", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(getFormPayload()),
        });
        const data = await parseJsonResponse(res);
        showStatus(data.message || "設定已儲存", Boolean(data.ok));
    } catch (err) {
        showStatus(`儲存失敗：${err.message}`, false);
    } finally {
        saveBtn.disabled = false;
    }
});

testBtn.addEventListener("click", async () => {
    testBtn.disabled = true;
    showStatus("正在測試連線，請稍候...", true);
    try {
        const res = await fetch("/api/test", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(getFormPayload()),
        });
        const data = await parseJsonResponse(res);
        showStatus(data.message || "測試完成", Boolean(data.ok));
    } catch (err) {
        showStatus(`測試連線時發生錯誤：${err.message}`, false);
    } finally {
        testBtn.disabled = false;
    }
});

shutdownBtn.addEventListener("click", async () => {
    shutdownBtn.disabled = true;
    try {
        await fetch("/api/shutdown", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: "{}",
        });
        showStatus("背景設定服務已關閉，現在可以直接關掉這個分頁。", true);
        saveBtn.disabled = true;
        testBtn.disabled = true;
    } catch {
        showStatus("背景設定服務已關閉，現在可以直接關掉這個分頁。", true);
    }
});

loadInitialConfig();