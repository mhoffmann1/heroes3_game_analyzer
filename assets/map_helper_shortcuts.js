document.addEventListener("keydown", function (event) {
    if (event.key.toLowerCase() !== "u" || event.repeat ||
            event.altKey || event.ctrlKey || event.metaKey) {
        return;
    }
    const active = document.activeElement;
    if (active && (active.isContentEditable ||
            active.closest("input, textarea, select, [role='combobox']"))) {
        return;
    }
    const shortcut = document.getElementById("map_level_shortcut");
    if (shortcut) {
        event.preventDefault();
        shortcut.click();
    }
});
