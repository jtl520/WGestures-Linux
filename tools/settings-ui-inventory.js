// Run inside either native settings host against its real settings snapshot.
// Capture choices and controls, leaving out user values and live status messages.
(() => {
    const all = (root, selector) => Array.from(root.querySelectorAll(selector));
    const text = element => element.textContent.trim();
    const navigate = key => document.querySelector('[data-page="' + key + '"]').click();
    const controls = root => all(root, 'input, select, textarea, canvas, button').map(node => {
        const label = node.closest('label');
        const name = node.getAttribute('aria-label') || label?.querySelector('span')?.textContent ||
            (node.tagName === 'BUTTON' ? text(node) : label?.textContent.trim());
        const item = {kind: node.type || node.localName, name: name || ''};
        if (node.options) item.choices = Array.from(node.options, text);
        for (const attr of ['min', 'max', 'step']) {
            if (node.hasAttribute(attr)) item[attr] = node.getAttribute(attr);
        }
        return item;
    });
    const sections = () => all(document, '#content section').map(section => ({
        title: text(section.querySelector('h2')),
        rows: all(section, '.setting-row').map(row => ({
            title: text(row.querySelector('.setting-label')),
            controls: controls(row)
        }))
    }));
    const inventory = {pages: all(document, 'nav button').map(node => node.title)};
    navigate('general');
    inventory.general = sections();
    navigate('gestures');
    document.querySelector('.toolbar .primary').click();
    const dialog = document.querySelector('#dialog-body');
    inventory.gesture = controls(dialog);
    const actionType = all(dialog, 'label').find(label => label.firstElementChild?.textContent === '动作类型').querySelector('select');
    inventory.actions = {};
    for (const option of Array.from(actionType.options)) {
        actionType.value = option.value;
        actionType.dispatchEvent(new Event('change'));
        inventory.actions[text(option)] = controls(dialog);
    }
    closeDialog();
    navigate('profiles');
    document.querySelector('.toolbar .primary').click();
    inventory.application = controls(dialog);
    closeDialog();
    navigate('backup');
    inventory.backup = sections();
    navigate('general');
    return inventory;
})()
