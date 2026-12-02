import { describe, expect, it } from "vitest";
import type { BlockNode, InlineNode, TreeDoc } from "@/lib/docTree";
import { treeToHtml, treeToPlainText } from "@/lib/docTree";
import { demoteListItem, promoteListItem, toggleList } from "@/components/rich-latex-editor/lists/commands";
import { reconcileDoc, renderDocForEdit } from "../treeDomCodec";

const text = (value: string): InlineNode => ({ type: "text", text: value });
const paragraph = (...content: InlineNode[]) => ({ type: "paragraph" as const, content });
const labelText = (value: string) => [text(value)];

function makeDescriptionDoc(): TreeDoc {
  const nestedTable = {
    type: "table" as const,
    rows: [[{ content: [text("table cell")] }]],
  };
  const nestedColumns = {
    type: "columns" as const,
    columns: [{
      width: 0.5,
      align: "left" as const,
      valign: "top" as const,
      content: [paragraph(text("column body"), { type: "math" as const, tex: "c_1" })],
    }],
  };
  const nestedDescription = {
    type: "list" as const,
    ordered: false,
    list_kind: "description" as const,
    items: [
      [paragraph(text("First description body")), nestedTable],
      [paragraph(text("Second description body")), nestedColumns],
    ],
    item_labels: [
      [text("Bước 1:")],
      [{ type: "text" as const, text: "Bước 2", marks: ["bold" as const] },
        { type: "math" as const, tex: "x^2" }],
    ],
  };
  const outer = {
    type: "list" as const,
    ordered: true,
    label_format: '(<img src=x onerror="x"> & "quoted")',
    start: 0,
    items: [
      [paragraph(text("outer one"))],
      [paragraph(text("outer two"))],
      [paragraph(text("outer three")), nestedDescription],
      [paragraph(text("outer four"))],
    ],
  };
  return { type: "doc", content: [outer] as unknown as BlockNode[] };
}

describe("TreeDoc list metadata in the rich editor", () => {
  it("round-trips the 002-style outer list and nested description labels in a table/columns tree", () => {
    const doc = makeDescriptionDoc();
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(doc, [], false);

    const outer = surface.querySelector<HTMLOListElement>("ol.rle-list");
    const description = surface.querySelector<HTMLUListElement>('[data-list-kind="description"]');
    expect(outer).not.toBeNull();
    expect(description).not.toBeNull();
    expect(outer?.dataset.listLabelFormat).toBe(doc.content[0].type === "list" ? doc.content[0].label_format : undefined);
    expect(outer?.dataset.listStart).toBe("0");
    expect(outer?.children).toHaveLength(4);
    expect(description?.querySelectorAll(":scope > li")).toHaveLength(2);
    expect(surface.querySelectorAll("table.rle-table")).toHaveLength(1);
    expect(surface.querySelector(".rle-columns")).not.toBeNull();
    expect(surface.querySelectorAll("[data-rle-item-label='true']")).toHaveLength(2);
    expect(surface.querySelector("[data-rle-item-label='true'] .rle-math[data-tex='x^2']")).not.toBeNull();
    expect(surface.querySelector('img[src="x"]')).toBeNull();
    expect(surface.querySelector("script")).toBeNull();

    const saved = reconcileDoc(surface, "center");
    const outerAfter = saved.content[0] as any;
    expect(outerAfter).toMatchObject({
      type: "list", ordered: true,
      label_format: doc.content[0].type === "list" ? doc.content[0].label_format : undefined,
      start: 0,
      items: expect.arrayContaining([expect.arrayContaining([
        expect.objectContaining({ type: "list", list_kind: "description", item_labels: expect.arrayContaining([
          expect.arrayContaining([expect.objectContaining({ type: "text", text: "Bước 1:" })]),
        ]) }),
      ])]),
    });
    const savedDescription = outerAfter.items[2].find((node: any) => node.type === "list");
    expect(savedDescription.item_labels).toEqual([
      [{ type: "text", text: "Bước 1:" }],
      [{ type: "text", text: "Bước 2", marks: ["bold"] }, { type: "math", tex: "x^2" }],
    ]);
    expect(savedDescription.items[0][0].content).toContainEqual({ type: "text", text: "First description body" });
    expect(savedDescription.items[0][1]).toMatchObject({ type: "table" });
    expect(savedDescription.items[1][1]).toMatchObject({ type: "columns" });
  });

  it("keeps null and empty labels distinct while edited labels and bodies follow their LI", () => {
    const list = {
      type: "list" as const,
      ordered: false,
      list_kind: "description" as const,
      item_labels: [labelText("A"), null, []],
      items: [
        [paragraph(text("A body")), {
          type: "list" as const, ordered: false,
          items: [[paragraph(text("nested item"))]],
        }],
        [paragraph(text("B body"))],
        [paragraph(text("C body"))],
      ],
    };
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit({ type: "doc", content: [list] } as unknown as TreeDoc, [], false);
    const root = surface.querySelector<HTMLUListElement>('[data-list-kind="description"]')!;
    const [liA, liB, liC] = Array.from(root.children) as HTMLLIElement[];
    const labelA = liA.querySelector<HTMLElement>("[data-rle-item-label='true']")!;
    labelA.replaceChildren(document.createTextNode("A edited"));
    const bodyA = liA.querySelector<HTMLElement>("[data-rle-item-body='true']")!;
    const paragraphA = bodyA.querySelector<HTMLElement>(".rle-p")!;
    paragraphA.append(document.createTextNode(" plus"));
    const injectedDiv = document.createElement("div");
    injectedDiv.textContent = " pasted div";
    bodyA.append(document.createTextNode(" plain sibling"), injectedDiv);

    // Reordering whole LI nodes must move their own labels and nested blocks.
    root.append(liA);
    liB.remove();
    const inserted = document.createElement("li");
    inserted.innerHTML = '<div data-rle-item-body="true"><p class="rle-p">Inserted body</p></div>';
    root.prepend(inserted);
    const saved = reconcileDoc(surface, "center");
    const after = (saved.content[0] as any);
    expect(after.item_labels).toEqual([
      null,
      [],
      [{ type: "text", text: "A edited" }],
    ]);
    expect(after.items.map((item: any[]) => item.map((block) => JSON.stringify(block)).join(" "))).toEqual([
      expect.stringContaining("Inserted body"),
      expect.stringContaining("C body"),
      expect.stringContaining("A body"),
    ]);
    const editedBody = JSON.stringify(after.items[2]);
    expect(editedBody).toContain("A body plus");
    expect(editedBody).toContain("plain sibling");
    expect(editedBody).toContain("pasted div");
    expect(after.items[2].filter((node: any) => node.type === "list")).toHaveLength(1);
  });

  it("retains all-null label arrays, zero starts, and explicit empty formats separately from absent metadata", () => {
    const allNull = {
      type: "list" as const, ordered: false, list_kind: "description" as const,
      item_labels: [null], items: [[paragraph(text("No explicit term"))]],
    };
    const emptyMetadata = {
      type: "list" as const, ordered: true, label_format: "", start: -3,
      item_labels: [null], items: [[paragraph(text("Ordinary item"))]],
    };
    const legacyNode = { type: "list" as const, ordered: true, items: [[paragraph(text("Legacy item"))]] };
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit({ type: "doc", content: [allNull, emptyMetadata, legacyNode] } as unknown as TreeDoc, [], false);
    const [descriptionEl, customEl, legacyEl] = Array.from(surface.querySelectorAll(".rle-list")) as HTMLElement[];
    expect(descriptionEl.dataset.itemLabels).toBe("true");
    expect(descriptionEl.querySelector("[data-rle-item-label='true']")).toBeNull();
    expect(customEl.hasAttribute("data-list-label-format")).toBe(true);
    expect(customEl.dataset.listLabelFormat).toBe("");
    expect(customEl.dataset.listStart).toBe("-3");
    expect(legacyEl.hasAttribute("data-list-label-format")).toBe(false);
    expect(legacyEl.hasAttribute("data-item-labels")).toBe(false);
    const saved = reconcileDoc(surface, "center").content as any[];
    expect(saved[0]).toMatchObject({ list_kind: "description", item_labels: [null] });
    expect(saved[1]).toMatchObject({ label_format: "", start: -3, item_labels: [null] });
    expect(saved[2]).not.toHaveProperty("label_format");
    expect(saved[2]).not.toHaveProperty("item_labels");

    const legacy = document.createElement("div");
    legacy.innerHTML = '<ol><li>legacy ordered</li></ol><ul><li>legacy bullet</li></ul>';
    expect(reconcileDoc(legacy, "center").content).toEqual([
      { type: "list", ordered: true, items: [[{ type: "paragraph", content: [{ type: "text", text: "legacy ordered" }] }]] },
      { type: "list", ordered: false, items: [[{ type: "paragraph", content: [{ type: "text", text: "legacy bullet" }] }]] },
    ]);
  });

  it("preserves ordered-list metadata when the selected list changes tag", () => {
    const list = {
      type: "list" as const, ordered: false, label_format: "<i>custom</i>", start: 0,
      item_labels: [labelText("manual")], items: [[paragraph(text("item"))]],
    };
    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit({ type: "doc", content: [list] } as unknown as TreeDoc, [], false);
    document.body.append(surface);
    const ul = surface.querySelector<HTMLUListElement>("ul.rle-list")!;
    const textNode = ul.querySelector(".rle-p")!.firstChild!;
    const selection = window.getSelection()!;
    const range = document.createRange();
    range.selectNodeContents(textNode);
    range.collapse(true);
    selection.removeAllRanges();
    selection.addRange(range);

    toggleList(true);

    const ol = surface.querySelector<HTMLOListElement>("ol.rle-list")!;
    expect(ol.dataset.listLabelFormat).toBe("<i>custom</i>");
    expect(ol.dataset.listStart).toBe("0");
    expect(ol.dataset.itemLabels).toBe("true");
    expect(reconcileDoc(surface, "center").content[0]).toMatchObject({
      type: "list", ordered: true, label_format: "<i>custom</i>", start: 0,
      item_labels: [[{ type: "text", text: "manual" }]],
    });

    const description = {
      type: "list" as const, ordered: false, list_kind: "description" as const,
      item_labels: [labelText("term")], items: [[paragraph(text("definition"))]],
    };
    const descriptionSurface = document.createElement("div");
    descriptionSurface.innerHTML = renderDocForEdit({ type: "doc", content: [description] } as unknown as TreeDoc, [], false);
    document.body.append(descriptionSurface);
    const descriptionText = descriptionSurface.querySelector(".rle-p")!.firstChild!;
    const descriptionSelection = window.getSelection()!;
    const descriptionRange = document.createRange();
    descriptionRange.selectNodeContents(descriptionText);
    descriptionRange.collapse(true);
    descriptionSelection.removeAllRanges();
    descriptionSelection.addRange(descriptionRange);
    toggleList(true);
    const converted = reconcileDoc(descriptionSurface, "center").content[0] as any;
    expect(converted.ordered).toBe(true);
    expect(converted).not.toHaveProperty("list_kind");
    expect(converted.item_labels).toEqual([[{ type: "text", text: "term" }]]);

    const nestedList = {
      type: "list" as const, ordered: false,
      items: [[paragraph(text("Existing nested item"))]],
    };
    const table = { type: "table" as const, rows: [[{ content: [text("middle block")] }]] };
    const parent = {
      type: "list" as const, ordered: true, label_format: "(\\arabic*)", start: -2,
      item_labels: [labelText("alpha"), labelText("beta")],
      items: [
        [paragraph(text("Previous")), table, nestedList],
        [paragraph(text("Moving body"))],
      ],
    };
    const commandSurface = document.createElement("div");
    commandSurface.innerHTML = renderDocForEdit({ type: "doc", content: [parent] } as unknown as TreeDoc, [], false);
    document.body.append(commandSurface);
    const parentList = commandSurface.querySelector<HTMLOListElement>("ol.rle-list")!;
    const [previous, moving] = Array.from(parentList.children) as HTMLLIElement[];
    expect(demoteListItem(moving)).toBe(true);
    expect(previous.querySelectorAll("ul.rle-list")).toHaveLength(1);
    const existingNested = previous.querySelector<HTMLUListElement>("ul.rle-list")!;
    expect(existingNested.children).toHaveLength(2);
    expect(moving.querySelector("[data-rle-item-label='true']")?.textContent).toBe("beta");

    const demotedTree = reconcileDoc(commandSurface, "center").content[0] as any;
    expect(demotedTree).toMatchObject({ label_format: "(\\arabic*)", start: -2, item_labels: [[{ type: "text", text: "alpha" }]] });
    const demotedNested = demotedTree.items[0].find((node: any) => node.type === "list");
    expect(demotedNested.items).toHaveLength(2);
    expect(demotedNested.item_labels).toEqual([null, [{ type: "text", text: "beta" }]]);
    expect(JSON.stringify(demotedTree)).toContain("Existing nested item");
    expect(JSON.stringify(demotedTree)).toContain("Moving body");

    expect(promoteListItem(moving)).toBe(true);
    expect(parentList.children).toHaveLength(2);
    expect(parentList.querySelectorAll("ul.rle-list")).toHaveLength(1);
    const promotedTree = reconcileDoc(commandSurface, "center").content[0] as any;
    expect(promotedTree.items).toHaveLength(2);
    expect(promotedTree.item_labels).toEqual([[{ type: "text", text: "alpha" }], [{ type: "text", text: "beta" }]]);
    expect(JSON.stringify(promotedTree).match(/Moving body/g)).toHaveLength(1);
    expect(JSON.stringify(promotedTree).match(/Existing nested item/g)).toHaveLength(1);
  });

  it("renders description labels in static HTML/text, keeps ordinary custom formatting unapplied, and ignores bad metadata safely", () => {
    const description = {
      type: "list" as const, ordered: false, list_kind: "description" as const,
      start: 1,
      item_labels: [[{ ...text("<script>unsafe</script>"), marks: ["bold"] as const }], []],
      items: [[paragraph(text("Description body"))], [paragraph(text("Explicitly empty"))]],
    };
    const ordinary = {
      type: "list" as const, ordered: true, label_format: "\\alph*.", start: 0,
      items: [[paragraph(text("Ordinary body"))]],
    };
    const doc = { type: "doc" as const, content: [description, ordinary] } as unknown as TreeDoc;
    const staticHtml = treeToHtml(doc, {});
    const plain = treeToPlainText(doc);
    expect(staticHtml).toContain("Description body");
    expect(staticHtml).toContain("Explicitly empty");
    expect(staticHtml).toContain("&lt;script&gt;unsafe&lt;/script&gt;");
    expect(staticHtml).not.toContain("<script>unsafe</script>");
    expect(staticHtml).toContain("<ol>");
    expect(staticHtml).not.toContain("\\alph*.");
    expect(plain).toContain("<script>unsafe</script>");
    expect(plain).toContain("Description body");
    expect(plain).toContain("Ordinary body");
    expect(plain).not.toContain("\\alph*.");

    const dangerousTex = '<img src="x" onerror="alert(1)">';
    const mathLabelDoc = {
      type: "doc" as const,
      content: [{
        type: "list" as const, ordered: false, list_kind: "description" as const,
        item_labels: [[{ type: "math" as const, tex: dangerousTex }]],
        items: [[paragraph(text("Math label body"))]],
      }],
    } as unknown as TreeDoc;
    const mathHtml = treeToHtml(mathLabelDoc, {});
    const mathSurface = document.createElement("div");
    mathSurface.innerHTML = mathHtml;
    expect(mathSurface.querySelector('img[src="x"]')).toBeNull();
    expect(mathSurface.querySelector("[onerror]")).toBeNull();
    expect(mathSurface.textContent).toContain(dangerousTex);
    const callbackInputs: string[] = [];
    treeToHtml(mathLabelDoc, {}, (tex) => {
      callbackInputs.push(tex);
      return "math-rendered";
    });
    expect(callbackInputs).toEqual([dangerousTex]);

    const surface = document.createElement("div");
    surface.innerHTML = renderDocForEdit(doc, [], false);
    const bad = surface.querySelector<HTMLElement>('[data-list-kind="description"]')!;
    bad.dataset.listStart = "NaN";
    bad.dataset.listKind = "<img src=x onerror=alert(1)>";
    expect(surface.querySelector("img[src='x']")).toBeNull();
    expect(surface.querySelector("[onerror]")).toBeNull();
    expect(surface.querySelector("script")).toBeNull();
    const recovered = reconcileDoc(surface, "center").content[0] as any;
    expect(recovered).not.toHaveProperty("start");
    expect(recovered).not.toHaveProperty("list_kind");
    expect(recovered.item_labels).toHaveLength(2);
  });
});
