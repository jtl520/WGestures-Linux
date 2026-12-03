// No version comparisons: probe the objects provided by the running compositor.
// Kept independent of GI so missing/changed APIs can be regression-tested.
export function probeInputCapabilities(shell, clutter) {
    const capabilities = {};
    const errors = [];
    let seat = null;
    let pointer = null;
    let keyboard = null;
    try {
        const context = shell.stage?.get_context?.() || shell.stage?.context;
        const backend = context?.get_backend?.() || clutter.get_default_backend?.();
        seat = backend?.get_default_seat?.() || null;
        // create_virtual_device takes InputDeviceType, not the similarly named
        // VirtualDeviceType bitmask. Never guess enum values across APIs.
        const types = clutter.InputDeviceType;
        if (seat?.create_virtual_device && Number.isInteger(types?.POINTER_DEVICE) &&
            Number.isInteger(types?.KEYBOARD_DEVICE)) {
            pointer = seat.create_virtual_device(types.POINTER_DEVICE);
            keyboard = seat.create_virtual_device(types.KEYBOARD_DEVICE);
        }
    } catch (error) {
        errors.push(`虚拟输入设备初始化失败：${error.message}`);
    }
    capabilities.capture = typeof shell.stage?.connect === 'function' &&
        typeof shell.stage?.disconnect === 'function';
    capabilities.pointerReplay = typeof pointer?.notify_button === 'function' &&
        pointer.get_device_type?.() === clutter.InputDeviceType?.POINTER_DEVICE;
    capabilities.keyboardInjection = typeof keyboard?.notify_keyval === 'function' &&
        keyboard.get_device_type?.() === clutter.InputDeviceType?.KEYBOARD_DEVICE;
    capabilities.pointerPosition = typeof shell.get_pointer === 'function';
    for (const [name, available] of Object.entries(capabilities)) {
        if (!available)
            errors.push(`缺少输入能力：${name}`);
    }
    return {seat, pointer, keyboard, report: {
        schemaVersion: 1, ready: errors.length === 0, capabilities, errors,
    }};
}
