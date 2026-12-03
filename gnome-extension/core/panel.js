export const PANEL_SCHEMA_VERSION = 2;
export const PANEL_SLOT_COUNT = 16;
export const PANEL_ITEM_TYPES = Object.freeze(['application', 'file', 'folder', 'url']);

export function visiblePanelRows(slots, expanded = false) {
    if (expanded)
        return 4;
    let last = -1;
    slots.slice(0, PANEL_SLOT_COUNT).forEach((item, index) => {
        if (item !== null && item !== undefined)
            last = index;
    });
    return Math.min(4, Math.max(1, Math.floor((last + 5) / 4)));
}

export function createDefaultPanel() {
    return {schemaVersion: PANEL_SCHEMA_VERSION, activePageId: 'page-1', pages: [
        {id: 'page-1', name: '第 1 页', slots: Array(PANEL_SLOT_COUNT).fill(null)},
    ]};
}

export function panelPage(config, pageId = null) {
    const page = config.pages.find(item => item.id === (pageId ?? config.activePageId));
    if (page)
        return page;
    if (pageId !== null && pageId !== undefined)
        throw new Error(`面板页面已不存在：${pageId}`);
    return config.pages[0];
}

export function validPanelTarget(type, target) {
    const value = String(target || '').trim();
    if (!value)
        return false;
    if (type === 'application')
        return !value.includes('\\');
    if (type === 'file' || type === 'folder')
        return value.startsWith('/');
    if (type === 'url')
        return /^https?:\/\/[^\s/?#]+(?:[/?#]|$)/i.test(value);
    return false;
}

export function defaultPanelLabel(type, target) {
    const value = String(target || '').trim();
    if (type === 'url') {
        const match = value.match(/^https?:\/\/([^/?#]+)/i);
        return match?.[1] || value;
    }
    if (type === 'application') {
        if (value.includes('/'))
            return value.replace(/\/+$/, '').split('/').at(-1) || value;
        const withoutSuffix = value.endsWith('.desktop') ? value.slice(0, -8) : value;
        return withoutSuffix.split('.').at(-1) || value;
    }
    return value.replace(/\/+$/, '').split('/').at(-1) || value;
}

// /proc comm holds at most 15 visible characters, so a long executable
// name can only match its truncated prefix.
export function matchesExecutableName(executable, commValue) {
    const name = String(executable || '').trim().split('/').pop();
    if (!name)
        return false;
    return String(commValue || '').trim() === name.slice(0, 15);
}

// Expand desktop-entry Exec field codes without invoking a shell. No files or
// URLs are supplied when a panel tile launches an application.
export function expandDesktopExec(argv, {name = '', icon = '', filename = ''} = {}) {
    const result = [];
    for (const argument of argv) {
        if (/^%[fFuUdDnNvm]$/.test(argument))
            continue;
        if (argument === '%i') {
            if (icon) result.push('--icon', icon);
            continue;
        }
        const expanded = argument.replace(/%([\s\S]|$)/g, (_match, code) => {
            if (!code) throw new Error('桌面启动命令包含不完整的 % 字段');
            if (code === '%') return '%';
            if (code === 'c') return name;
            if (code === 'k') return filename;
            if ('fudDnNvm'.includes(code)) return '';
            if ('FUi'.includes(code))
                throw new Error(`桌面启动字段 %${code} 必须单独作为参数`);
            throw new Error(`不支持的桌面启动字段：%${code}`);
        });
        result.push(expanded);
    }
    if (!result.length || !result[0])
        throw new Error('桌面启动命令缺少可执行程序');
    return result;
}

function normalizedId(value, fallback, seen, reserved) {
    let id = String(value || '').trim();
    if (!id || seen.has(id)) {
        id = fallback;
        for (let suffix = 2; seen.has(id) || reserved.has(id); suffix++)
            id = `${fallback}-${suffix}`;
    }
    seen.add(id);
    return id;
}

function normalizeSlots(raw, warnings) {
    const seenIds = new Set();
    const reservedIds = new Set(raw.slots.map(item => String(item?.id || '').trim()).filter(Boolean));
    const slots = Array.from({length: PANEL_SLOT_COUNT}, (_unused, index) => {
        const item = raw.slots[index];
        if (item === null || item === undefined)
            return null;
        if (typeof item !== 'object' || !PANEL_ITEM_TYPES.includes(item.type) ||
            !validPanelTarget(item.type, item.target)) {
            warnings.push(`已忽略第 ${index + 1} 个无效面板格子`);
            return null;
        }
        const id = normalizedId(item.id, `slot-${index + 1}`, seenIds, reservedIds);
        const target = String(item.target).trim();
        const normalized = {
            id,
            label: String(item.label || '').trim() || defaultPanelLabel(item.type, target),
            type: item.type,
            target,
        };
        for (const key of ['description', 'arguments', 'workingDirectory', 'browser']) {
            const value = String(item[key] || '').trim();
            if (value)
                normalized[key] = value;
        }
        if (normalized.workingDirectory && !normalized.workingDirectory.startsWith('/'))
            delete normalized.workingDirectory;
        if (normalized.browser && normalized.browser.includes('/') &&
            !normalized.browser.startsWith('/'))
            delete normalized.browser;
        if (item.runAsAdministrator)
            normalized.runAsAdministrator = true;
        if (item.activateIfRunning)
            normalized.activateIfRunning = true;
        return normalized;
    });
    if (raw.slots.length !== PANEL_SLOT_COUNT)
        warnings.push('面板格子数量已调整为 16 个');
    return slots;
}

export function normalizePanel(raw) {
    if (!raw || typeof raw !== 'object' || ![1, PANEL_SCHEMA_VERSION].includes(raw.schemaVersion))
        throw new Error(`Unsupported panel configuration schema: ${raw?.schemaVersion}`);
    let rawPages;
    if (raw.schemaVersion === 1) {
        if (!Array.isArray(raw.slots))
            throw new Error('Panel slots must be an array');
        rawPages = [{id: 'page-1', name: '第 1 页', slots: raw.slots}];
    } else {
        if (!Array.isArray(raw.pages) || !raw.pages.length)
            throw new Error('Panel pages must be a non-empty array');
        rawPages = raw.pages;
    }
    // Reject broken page containers as a whole, so recovery preserves their
    // original bytes instead of silently dropping a user's page.
    if (rawPages.some(page => !page || typeof page !== 'object' || Array.isArray(page) || !Array.isArray(page.slots)))
        throw new Error('Each panel page must contain a slots array');
    const warnings = [];
    const seen = new Set();
    const reserved = new Set(rawPages.map(page => String(page.id || '').trim()).filter(Boolean));
    const pages = rawPages.map((page, index) => ({
        id: normalizedId(page.id, `page-${index + 1}`, seen, reserved),
        name: String(page.name || '').trim() || `第 ${index + 1} 页`,
        slots: normalizeSlots(page, warnings),
    }));
    const activePageId = pages.some(page => page.id === raw.activePageId) ? raw.activePageId : pages[0].id;
    return {config: {schemaVersion: PANEL_SCHEMA_VERSION, activePageId, pages}, warnings};
}
