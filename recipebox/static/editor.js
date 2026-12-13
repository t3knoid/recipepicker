// Rich-text (Quill) editors with an "HTML" source toggle. Each .rte div becomes an
// editor; on submit its HTML goes into a hidden input of the same name.
(function () {
  const form = document.getElementById("recipe-form");
  if (!form || !window.Quill) return;
  const toolbar = [
    [{ header: [2, 3, false] }],
    ["bold", "italic", "underline", "strike"],
    [{ list: "ordered" }, { list: "bullet" }],
    ["link", "blockquote", "image"],
    ["clean"],
  ];
  const editors = [];

  document.querySelectorAll(".rte").forEach((el) => {
    const name = el.dataset.name;
    const initial = el.innerHTML;
    el.innerHTML = "";
    const host = document.createElement("div");
    el.appendChild(host);
    const quill = new Quill(host, { theme: "snow", modules: { toolbar } });
    quill.clipboard.dangerouslyPasteHTML(initial); // sanitized again on the server

    const source = document.createElement("textarea");
    source.className = "html-source";
    source.rows = 10;
    source.hidden = true;
    source.spellcheck = false;
    el.appendChild(source);

    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "btn small ghost";
    toggle.textContent = "HTML";
    toggle.title = "Edit raw HTML";
    el.parentElement.querySelector(".label").appendChild(toggle);

    const hidden = document.createElement("input");
    hidden.type = "hidden";
    hidden.name = name;
    form.appendChild(hidden);

    const ed = {
      html() {
        if (!source.hidden) return source.value;
        // Quill 2.0.x emits &nbsp; for every space in semantic HTML; undo that.
        const h = quill.getSemanticHTML().replace(/&nbsp;/g, " ");
        return h === "<p></p>" ? "" : h;
      },
    };
    toggle.addEventListener("click", () => {
      if (source.hidden) {
        source.value = ed.html();
        source.hidden = false;
        host.parentElement.querySelector(".ql-toolbar").hidden = true;
        host.hidden = true;
        toggle.textContent = "Visual";
      } else {
        quill.setContents([]);
        quill.clipboard.dangerouslyPasteHTML(source.value);
        source.hidden = true;
        host.parentElement.querySelector(".ql-toolbar").hidden = false;
        host.hidden = false;
        toggle.textContent = "HTML";
      }
    });
    editors.push([hidden, ed]);
  });

  form.addEventListener("submit", () => {
    editors.forEach(([hidden, ed]) => (hidden.value = ed.html()));
  });
})();
