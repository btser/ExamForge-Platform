function currentListItem() {
  const node = window.getSelection()?.anchorNode;
  const element =
    node?.nodeType === Node.ELEMENT_NODE
      ? (node as Element)
      : node?.parentElement;
  return element?.closest("li") as HTMLLIElement | null;
}

const LIST_METADATA = ["data-list-label-format", "data-list-start", "data-list-kind", "data-item-labels"];

function copyListMetadata(source: HTMLElement, target: HTMLElement, ordinary = false) {
  for (const name of LIST_METADATA) {
    if (ordinary && name === "data-list-kind") continue;
    if (source.hasAttribute(name)) target.setAttribute(name, source.getAttribute(name)!);
  }
  if (!ordinary && source.dataset.listKind === "description") {
    target.style.listStyleType = "none";
    target.style.margin = "0";
    target.style.padding = "0";
  }
}

function extractItemAsParagraph(item: HTMLLIElement) {
  const list = item.parentElement as HTMLOListElement | HTMLUListElement;
  const trailing = list.cloneNode(false) as HTMLOListElement | HTMLUListElement;
  let sibling = item.nextElementSibling;
  while (sibling) {
    const next = sibling.nextElementSibling;
    trailing.append(sibling);
    sibling = next;
  }
  const paragraph = document.createElement("p");
  paragraph.className = "rle-p";
  const label = Array.from(item.querySelectorAll<HTMLElement>('[data-rle-item-label="true"]'))
    .find((node) => node.closest("li") === item);
  const enhanced = !!label || !!item.querySelector(':scope > [data-rle-item-body="true"]')
    || LIST_METADATA.some((name) => list.hasAttribute(name));
  const extracted: Node[] = [];
  if (enhanced) {
    for (const node of Array.from(item.childNodes)) {
      if (node === label) continue;
      if (node instanceof HTMLElement && node.dataset.rleLabelSeparator === "true") continue;
      if (node instanceof HTMLElement && node.dataset.rleItemBody === "true") extracted.push(...Array.from(node.childNodes));
      else extracted.push(node);
    }
    const hasLabel = !!label && (!!label.textContent?.replace(/\u200b/g, "")
      || !!label.querySelector('.rle-math, .rle-mathblock, .rle-imginline, img, br'));
    if (hasLabel && label) {
      label.removeAttribute("data-rle-item-label");
      label.removeAttribute("contenteditable");
      label.classList.remove("rle-item-label");
      const first = extracted[0];
      if (first instanceof HTMLElement && first.tagName === "P") {
        first.prepend(label, document.createTextNode(" "));
      } else {
        paragraph.append(label);
        extracted.unshift(paragraph);
      }
    }
    if (!extracted.length) extracted.push(paragraph);
    for (const node of extracted) {
      if (node instanceof HTMLElement && node.tagName === "P") node.style.removeProperty("display");
    }
  } else {
    paragraph.append(...Array.from(item.childNodes));
    extracted.push(paragraph);
  }
  item.remove();

  if (list.children.length) list.after(...extracted);
  else list.replaceWith(...extracted);
  if (trailing.children.length) extracted[extracted.length - 1].parentNode?.insertBefore(trailing, extracted[extracted.length - 1].nextSibling);
  return paragraph;
}

export function toggleList(ordered: boolean) {
  const item = currentListItem();
  if (!item) {
    document.execCommand(ordered ? "insertOrderedList" : "insertUnorderedList");
    return;
  }
  const list = item.parentElement as HTMLOListElement | HTMLUListElement;
  const expected = ordered ? "OL" : "UL";
  if (list.tagName !== expected || list.dataset.listKind === "description") {
    const replacement = document.createElement(ordered ? "ol" : "ul");
    replacement.className = "rle-list";
    copyListMetadata(list, replacement, true);
    if (list.dataset.listKind === "description") {
      for (const child of Array.from(list.children) as HTMLElement[]) {
        const explicit = Array.from(child.querySelectorAll<HTMLElement>('[data-rle-item-label="true"]'))
          .some((label) => label.closest("li") === child);
        if (!explicit) child.style.removeProperty("list-style-type");
      }
    }
    replacement.append(...Array.from(list.childNodes));
    list.replaceWith(replacement);
    return;
  }
  extractItemAsParagraph(item);
}

export function demoteListItem(item: HTMLLIElement) {
  const previous = item.previousElementSibling as HTMLLIElement | null;
  if (!previous) return false;
  const parentList = item.parentElement as HTMLOListElement | HTMLUListElement;
  let nested = previous.lastElementChild as
    | HTMLOListElement
    | HTMLUListElement
    | null;
  if (nested instanceof HTMLElement && nested.dataset.rleItemBody === "true") {
    nested = nested.lastElementChild as HTMLOListElement | HTMLUListElement | null;
  }
  if (!nested || !/^(OL|UL)$/.test(nested.tagName)) {
    nested = document.createElement(parentList.tagName.toLowerCase()) as
      | HTMLOListElement
      | HTMLUListElement;
    nested.className = "rle-list";
    copyListMetadata(parentList, nested);
    previous.append(nested);
  }
  nested.append(item);
  return true;
}

export function promoteListItem(item: HTMLLIElement) {
  const list = item.parentElement as HTMLOListElement | HTMLUListElement;
  const parentItem = list.parentElement?.closest("li") as HTMLLIElement | null;
  if (parentItem) {
    parentItem.parentElement?.insertBefore(item, parentItem.nextSibling);
    if (!list.children.length) list.remove();
    return true;
  }
  extractItemAsParagraph(item);
  return true;
}

export function handleListTab(event: KeyboardEvent) {
  if (event.key !== "Tab") return false;
  const item = currentListItem();
  if (!item) return false;
  event.preventDefault();
  return event.shiftKey ? promoteListItem(item) : demoteListItem(item);
}
