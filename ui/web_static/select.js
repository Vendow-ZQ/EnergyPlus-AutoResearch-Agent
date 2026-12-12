// Keep native values and validation for forms while placing the option list below its field.
const controls = new WeakMap();
let openControl;
let nextId = 0;

export function syncSelect(select) {
  controls.get(select)?.sync();
}

export function enhanceSelect(select) {
  const label = select.labels[0];
  const wrapper = document.createElement("span");
  wrapper.className = "select-field";
  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.className = "select-trigger";
  trigger.setAttribute("role", "combobox");
  trigger.setAttribute("aria-expanded", "false");
  const caption = document.createElement("span");
  trigger.append(caption);
  const menu = document.createElement("span");
  menu.className = "select-menu";
  menu.id = `workspace-options-${++nextId}`;
  menu.setAttribute("role", "listbox");
  const popover = typeof menu.showPopover === "function";
  if (popover) menu.setAttribute("popover", "manual");
  else menu.hidden = true;
  trigger.setAttribute("aria-controls", menu.id);

  select.before(wrapper);
  wrapper.append(select, trigger, menu);
  select.classList.add("select-source");
  select.tabIndex = -1;
  select.setAttribute("aria-hidden", "true");
  label?.addEventListener("click", event => {
    if (event.target.closest(".select-field")) return;
    event.preventDefault();
    trigger.focus();
  });

  let rows = [], active = -1;
  const enabled = () => rows.filter(row => row.getAttribute("aria-disabled") !== "true");

  function position() {
    const frame = trigger.getBoundingClientRect();
    menu.style.left = `${frame.left}px`;
    menu.style.top = `${frame.bottom + 4}px`;
    menu.style.width = `${Math.min(frame.width, window.innerWidth - frame.left - 8)}px`;
    menu.style.maxHeight = `${Math.min(270, Math.max(0, window.innerHeight - frame.bottom - 12))}px`;
  }

  function highlight(index) {
    rows[active]?.classList.remove("active");
    active = index;
    const row = rows[active];
    if (row) {
      trigger.setAttribute("aria-activedescendant", row.id);
      row.classList.add("active");
      row.scrollIntoView({block:"nearest"});
    } else {
      trigger.removeAttribute("aria-activedescendant");
    }
  }

  function close() {
    if (openControl !== control) return;
    openControl = undefined;
    trigger.removeAttribute("aria-activedescendant");
    trigger.setAttribute("aria-expanded", "false");
    if (popover) menu.hidePopover();
    else menu.hidden = true;
  }

  function pick(index) {
    const option = select.options[index];
    if (!option || option.disabled) return;
    close();
    if (select.selectedIndex !== index) {
      select.selectedIndex = index;
      sync();
      select.dispatchEvent(new Event("input", {bubbles:true}));
      select.dispatchEvent(new Event("change", {bubbles:true}));
    }
  }

  function sync() {
    const selected = select.selectedOptions[0];
    const name = select.getAttribute("aria-label") || label?.firstChild?.textContent.trim();
    trigger.setAttribute("aria-label", name);
    menu.setAttribute("aria-label", name);
    caption.textContent = selected?.text || (document.documentElement.lang === "en" ? "Select an option" : "请选择");
    wrapper.hidden = select.hidden;
    trigger.disabled = select.disabled || !select.options.length;
    if (selected?.value) trigger.removeAttribute("aria-invalid");
    if (openControl !== control) return;
    if (trigger.disabled || !trigger.getClientRects().length) {
      close();
      return;
    }
    const options = Array.from(select.options);
    const unchanged = rows.length === options.length && options.every((option, index) =>
      rows[index].textContent === option.text &&
      rows[index].getAttribute("aria-disabled") === String(option.disabled));
    if (!unchanged) {
      rows = options.map((option, index) => {
        const row = document.createElement("span");
        row.className = "select-option";
        row.textContent = option.text;
        row.id = `${menu.id}-${index}`;
        row.setAttribute("role", "option");
        row.setAttribute("aria-disabled", String(option.disabled));
        row.onclick = () => pick(index);
        return row;
      });
      menu.replaceChildren(...rows);
      highlight(select.selectedIndex);
    }
    rows.forEach((row, index) => row.setAttribute("aria-selected", String(index === select.selectedIndex)));
  }

  function open() {
    if (trigger.disabled || openControl === control) return;
    openControl?.close();
    openControl = control;
    if (window.innerHeight - trigger.getBoundingClientRect().bottom < 150) {
      trigger.scrollIntoView({block:"center"});
    }
    position();
    trigger.setAttribute("aria-expanded", "true");
    if (popover) menu.showPopover();
    else menu.hidden = false;
    sync();
    highlight(select.selectedIndex >= 0 ? select.selectedIndex : rows.indexOf(enabled()[0]));
  }

  const control = {wrapper, menu, close, position, sync};
  controls.set(select, control);
  select.addEventListener("change", sync);
  select.addEventListener("invalid", event => {
    event.preventDefault();
    trigger.setAttribute("aria-invalid", "true");
    trigger.focus();
  });
  new MutationObserver(sync).observe(select, {attributes:true, childList:true, subtree:true, characterData:true});
  trigger.onclick = () => openControl === control ? close() : open();
  menu.onmousedown = event => event.preventDefault();
  trigger.onkeydown = event => {
    const opened = openControl === control;
    if (event.key === "Tab") {
      close();
      return;
    }
    if (opened && event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
      event.preventDefault();
      open();
      const available = enabled();
      const offset = available.indexOf(rows[active]);
      const next = {
        ArrowDown: Math.min(available.length - 1, offset + 1),
        ArrowUp: Math.max(0, offset - 1),
        Home: 0,
        End: available.length - 1,
      }[event.key];
      highlight(rows.indexOf(available[next]));
    } else if (opened && ["Enter", " "].includes(event.key)) {
      event.preventDefault();
      pick(active);
    }
  };
  sync();
}

document.addEventListener("pointerdown", event => {
  if (openControl && !openControl.wrapper.contains(event.target)) openControl.close();
});
document.addEventListener("focusin", event => {
  if (openControl && !openControl.wrapper.contains(event.target)) openControl.close();
});
document.addEventListener("close", event => {
  if (openControl && event.target.contains(openControl.wrapper)) openControl.close();
}, true);
window.addEventListener("resize", () => openControl?.position());
window.addEventListener("scroll", event => {
  if (openControl && event.target !== openControl.menu) openControl.position();
}, true);
