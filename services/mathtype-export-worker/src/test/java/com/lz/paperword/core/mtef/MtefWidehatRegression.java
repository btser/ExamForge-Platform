package com.lz.paperword.core.mtef;

import com.lz.paperword.core.latex.LaTeXNode;
import com.lz.paperword.core.latex.LaTeXParser;
import com.lz.paperword.core.mathml.MathIRNode;

import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;

/** Code-only checks for parser, MathIR, and MTEF support of extensible wide hats. */
public final class MtefWidehatRegression {
    private static int assertions;

    private MtefWidehatRegression() {}

    public static void main(String[] args) {
        source033GeometryAngleIsPreservedAsWideHat();
        source033PrimedAngleIsPreservedAsWideHat();
        wideHatMatchesNativeMathTypeStructure();
        oldWideHatWithoutExpandGlyphIsRejected();
        narrowHatStillUsesCharacterEmbellishment();
        wideHatDoesNotChangeAdjacentFormulaContent();
        System.out.println("MtefWidehatRegression: PASS (" + assertions + " assertions)");
    }

    private static void source033GeometryAngleIsPreservedAsWideHat() {
        assertWideHat("\\widehat{BOE} = 180^\\circ - 2\\alpha = 180^\\circ - 2 \\cdot 30^\\circ = 120^\\circ",
            "B", "O", "E");
    }

    private static void source033PrimedAngleIsPreservedAsWideHat() {
        String latex = "\\sin(\\widehat{BO'E'}) = \\frac{d}{R'} = \\frac{1}{2}"
            + " \\Rightarrow \\widehat{BO'E'} = 30^\\circ";
        LaTeXParser parser = new LaTeXParser();
        LaTeXNode ast = parser.parseLaTeX(latex);
        require(findCommand(ast, "\\widehat") != null, "033 primed angle must parse as a widehat command");
        MathIRNode ir = parser.parseMathIR(latex);
        require(findAccent(ir, "\\widehat") != null,
            "033 primed angle must reach MathIR as an over accent, not UNSUPPORTED");

        MtefRecordNormalizer.NormalizationReport report = render(latex);
        List<Integer> hats = findTemplates(report.records(), MtefRecord.TM_HAT);
        require(hats.size() == 2, "033 full primed-angle formula should emit two TM_HAT templates");
        for (int hat : hats) {
            String content = templateContent(report.records(), hat);
            require(content.contains("BO'E'"),
                "each widehat must cover the complete BO'E' argument");
        }
        require(countPrimeCharacters(report.records()) >= 2,
            "widehat argument must retain both prime marks in BO'E'");
        require(hasTemplate(report, MtefRecord.TM_FRACT),
            "following fraction must remain structured after the primed widehat");
        require(!hasUnsupported(ir), "033 primed angle MathIR must contain no UNSUPPORTED node");
    }

    private static void narrowHatStillUsesCharacterEmbellishment() {
        MtefRecordNormalizer.NormalizationReport report = render("\\hat{x}");
        require(report.recordCounts().getOrDefault("EMBELL", 0) == 1,
            "single-character \\hat{x} must preserve the existing EMB_HAT path");
        require(findTemplates(report.records(), MtefRecord.TM_HAT).isEmpty(),
            "single-character \\hat{x} must not be changed to a stretchable TM_HAT");

        MtefRecordNormalizer.NormalizationReport wide = render("\\widehat{x}");
        require(findTemplates(wide.records(), MtefRecord.TM_HAT).size() == 1,
            "single-character \\widehat{x} must use the extensible TM_HAT template");
        require(wideHatIsWellFormed(wide.records(), findTemplates(wide.records(), MtefRecord.TM_HAT).get(0)),
            "single-character \\widehat{x} must include the direct FN_EXPAND U+0302 glyph slot");
        require(wide.recordCounts().getOrDefault("EMBELL", 0) == 0,
            "single-character \\widehat{x} must not collapse to the narrow EMB_HAT embellishment");
    }

    private static void wideHatDoesNotChangeAdjacentFormulaContent() {
        MtefRecordNormalizer.NormalizationReport wide = render("\\widehat{BOE} + z");
        List<Integer> hats = findTemplates(wide.records(), MtefRecord.TM_HAT);
        require(hats.size() == 1, "adjacent-content fixture must contain exactly one TM_HAT");
        require(countCharacters(wide.records(), 'z') == 1,
            "adjacent z must remain after widehat serialization");
        int zIndex = findCharacter(wide.records(), 'z');
        require(zIndex >= 0 && sizeBefore(wide.records(), zIndex) == MtefRecord.FULL,
            "adjacent z after widehat must remain at the parent FULL size");

        MtefRecordNormalizer.NormalizationReport control = render("\\hat{B}O E + z");
        require(countCharacters(control.records(), 'z') == 1,
            "control formula must contain exactly one adjacent z");
        require(wide.recordCounts().getOrDefault("CHAR", 0)
                >= control.recordCounts().getOrDefault("CHAR", 0) - 1,
            "widehat serialization must not drop neighboring expression characters");
    }

    private static void assertWideHat(String latex, String... expectedLetters) {
        LaTeXParser parser = new LaTeXParser();
        LaTeXNode ast = parser.parseLaTeX(latex);
        require(findCommand(ast, "\\widehat") != null,
            "source formula must parse \\widehat as a command: " + latex);
        MathIRNode ir = parser.parseMathIR(latex);
        require(findAccent(ir, "\\widehat") != null,
            "source formula must reach MathIR as a widehat accent: " + latex);
        require(!hasUnsupported(ir), "source formula MathIR must contain no UNSUPPORTED node: " + latex);

        MtefRecordNormalizer.NormalizationReport report = render(latex);
        List<Integer> hats = findTemplates(report.records(), MtefRecord.TM_HAT);
        require(hats.size() == 1, "multi-character widehat must use one TM_HAT: " + latex);
        require(wideHatIsWellFormed(report.records(), hats.get(0)),
            "TM_HAT must contain LINE, END, CHAR FN_EXPAND U+0302, END: " + latex);
        String content = templateContent(report.records(), hats.get(0));
        for (String letter : expectedLetters) {
            require(content.contains(letter), "TM_HAT slot must contain " + letter + ": " + latex);
        }
        require(report.recordCounts().getOrDefault("EMBELL", 0) == 0,
            "widehat group must not be lowered as a narrow character embellishment: " + latex);
    }

    private static String templateContent(List<MtefRecordNormalizer.CanonicalRecord> records, int template) {
        int cursor = template + 1;
        while (cursor < records.size() && isSizeRecord(records.get(cursor).tag())) cursor++;
        require(cursor < records.size() && records.get(cursor).tag() == MtefRecord.LINE,
            "TM_HAT must have its content in a direct LINE slot");
        int end = matchingEnd(records, cursor);
        require(end > cursor, "TM_HAT direct content LINE must be terminated");
        require(end + 2 < records.size(), "TM_HAT must contain the extensible hat glyph after its content slot");
        MtefRecordNormalizer.CanonicalRecord glyph = records.get(end + 1);
        require(glyph.tag() == MtefRecord.CHAR && glyph.typeface() != null
                && (glyph.typeface() & 0x7F) == MtefRecord.FN_EXPAND && characterCode(glyph) == 0x0302,
            "TM_HAT must write CHAR FN_EXPAND U+0302 after the content LINE");
        require(records.get(end + 2).tag() == MtefRecord.END && templateEnd(records, template) == end + 2,
            "TM_HAT must close immediately after the extensible hat glyph");
        return charsIn(records, cursor, end);
    }

    private static void wideHatMatchesNativeMathTypeStructure() {
        MtefRecordNormalizer.NormalizationReport nativeReport = MtefRecordNormalizer.normalize(loadNativeAbcFixture());
        List<Integer> nativeHats = findTemplates(nativeReport.records(), MtefRecord.TM_HAT);
        require(nativeHats.size() == 1, "saved MathType reference formula must have exactly one TM_HAT");
        require(wideHatIsWellFormed(nativeReport.records(), nativeHats.get(0)),
            "saved MathType reference TM_HAT must contain its FN_EXPAND U+0302 glyph");
        require(templateContent(nativeReport.records(), nativeHats.get(0)).equals("ABC"),
            "saved MathType reference widehat slot must contain ABC");

        MtefRecordNormalizer.NormalizationReport produced = render("\\widehat{ABC}");
        List<Integer> producedHats = findTemplates(produced.records(), MtefRecord.TM_HAT);
        require(producedHats.size() == 1, "converter reference formula must have exactly one TM_HAT");
        require(templateContent(produced.records(), producedHats.get(0)).equals("ABC"),
            "converter widehat slot must contain ABC");
        require(hatBlockSignature(nativeReport.records(), nativeHats.get(0))
                .equals(hatBlockSignature(produced.records(), producedHats.get(0))),
            "converter TM_HAT block must match saved MathType structure, ignoring character-font differences");
    }

    private static void oldWideHatWithoutExpandGlyphIsRejected() {
        MtefRecordNormalizer.NormalizationReport report = render("\\widehat{ABC}");
        int hat = findTemplates(report.records(), MtefRecord.TM_HAT).get(0);
        List<MtefRecordNormalizer.CanonicalRecord> legacyShape = new ArrayList<>(report.records());
        int glyph = directExpandHatGlyph(legacyShape, hat);
        require(glyph >= 0, "control serialization must contain the direct widehat glyph before building negative fixture");
        legacyShape.remove(glyph);
        require(!wideHatIsWellFormed(legacyShape, hat),
            "legacy TM_HAT with only a content LINE and template END must be rejected");
    }

    private static boolean wideHatIsWellFormed(List<MtefRecordNormalizer.CanonicalRecord> records, int template) {
        int cursor = template + 1;
        while (cursor < records.size() && isSizeRecord(records.get(cursor).tag())) cursor++;
        if (cursor >= records.size() || records.get(cursor).tag() != MtefRecord.LINE) return false;
        int lineEnd = matchingEnd(records, cursor);
        if (lineEnd <= cursor || lineEnd + 2 >= records.size()) return false;
        MtefRecordNormalizer.CanonicalRecord glyph = records.get(lineEnd + 1);
        return glyph.tag() == MtefRecord.CHAR
            && glyph.typeface() != null
            && (glyph.typeface() & 0x7F) == MtefRecord.FN_EXPAND
            && characterCode(glyph) == 0x0302
            && records.get(lineEnd + 2).tag() == MtefRecord.END
            && templateEnd(records, template) == lineEnd + 2;
    }

    private static int directExpandHatGlyph(List<MtefRecordNormalizer.CanonicalRecord> records, int template) {
        int cursor = template + 1;
        while (cursor < records.size() && isSizeRecord(records.get(cursor).tag())) cursor++;
        if (cursor >= records.size() || records.get(cursor).tag() != MtefRecord.LINE) return -1;
        int lineEnd = matchingEnd(records, cursor);
        int glyphIndex = lineEnd + 1;
        if (glyphIndex >= records.size()) return -1;
        MtefRecordNormalizer.CanonicalRecord glyph = records.get(glyphIndex);
        return glyph.tag() == MtefRecord.CHAR && glyph.typeface() != null
            && (glyph.typeface() & 0x7F) == MtefRecord.FN_EXPAND && characterCode(glyph) == 0x0302
                ? glyphIndex : -1;
    }

    private static int templateEnd(List<MtefRecordNormalizer.CanonicalRecord> records, int template) {
        int depth = 1;
        for (int index = template + 1; index < records.size(); index++) {
            int tag = records.get(index).tag();
            if (opensRecordList(records.get(index))) depth++;
            else if (tag == MtefRecord.END && --depth == 0) return index;
        }
        return -1;
    }

    private static boolean opensRecordList(MtefRecordNormalizer.CanonicalRecord record) {
        return record.tag() == MtefRecord.TMPL || record.tag() == MtefRecord.PILE
            || record.tag() == MtefRecord.MATRIX || record.tag() == MtefRecord.EMBELL
            || (record.tag() == MtefRecord.LINE && !Boolean.TRUE.equals(record.nullLine()));
    }

    private static String hatBlockSignature(List<MtefRecordNormalizer.CanonicalRecord> records, int template) {
        int end = templateEnd(records, template);
        require(end > template, "TM_HAT must have a closing END for native structure comparison");
        StringBuilder signature = new StringBuilder();
        for (int index = template; index <= end; index++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(index);
            if (isSizeRecord(record.tag())) continue;
            if (record.tag() == MtefRecord.CHAR) {
                signature.append("CHAR:").append(characterCode(record)).append('|');
            } else if (record.tag() == MtefRecord.TMPL) {
                signature.append("TMPL:").append(record.selector()).append(':').append(record.variation()).append('|');
            } else {
                signature.append(record.tag()).append('|');
            }
        }
        return signature.toString();
    }

    private static byte[] loadNativeAbcFixture() {
        try (InputStream input = MtefWidehatRegression.class.getResourceAsStream("/widehat-native-abc.mtef")) {
            if (input == null) throw new AssertionError("minimal MathType widehat reference fixture is missing");
            return input.readAllBytes();
        } catch (IOException exception) {
            throw new AssertionError("cannot read minimal MathType widehat reference fixture", exception);
        }
    }

    private static int characterCode(MtefRecordNormalizer.CanonicalRecord record) {
        Integer code = record.value() != null ? record.value() : record.mtcode();
        return code == null ? -1 : code;
    }

    private static int matchingEnd(List<MtefRecordNormalizer.CanonicalRecord> records, int start) {
        int depth = 0;
        for (int index = start; index < records.size(); index++) {
            int tag = records.get(index).tag();
            if ((tag == MtefRecord.LINE && !Boolean.TRUE.equals(records.get(index).nullLine()))
                    || tag == MtefRecord.TMPL || tag == MtefRecord.PILE
                    || tag == MtefRecord.MATRIX || tag == MtefRecord.EMBELL) {
                depth++;
            } else if (tag == MtefRecord.END && --depth == 0) {
                return index;
            }
        }
        return -1;
    }

    private static List<Integer> findTemplates(List<MtefRecordNormalizer.CanonicalRecord> records, int selector) {
        List<Integer> found = new ArrayList<>();
        for (int index = 0; index < records.size(); index++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(index);
            if (record.tag() == MtefRecord.TMPL && Integer.valueOf(selector).equals(record.selector())) {
                found.add(index);
            }
        }
        return found;
    }

    private static String charsIn(List<MtefRecordNormalizer.CanonicalRecord> records, int start, int end) {
        StringBuilder value = new StringBuilder();
        for (int index = start; index <= end && index < records.size(); index++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(index);
            if (record.tag() == MtefRecord.CHAR) {
                Integer codePoint = record.value() != null ? record.value() : record.mtcode();
                if (codePoint != null) value.appendCodePoint(codePoint);
            }
        }
        return value.toString();
    }

    private static long countPrimeCharacters(List<MtefRecordNormalizer.CanonicalRecord> records) {
        return records.stream().filter(record -> record.tag() == MtefRecord.CHAR)
            .map(record -> record.value() != null ? record.value() : record.mtcode())
            .filter(codePoint -> codePoint != null && (codePoint == '\'' || codePoint == 0x2032))
            .count();
    }

    private static long countCharacters(List<MtefRecordNormalizer.CanonicalRecord> records, char value) {
        return records.stream().filter(record -> record.tag() == MtefRecord.CHAR)
            .map(record -> record.value() != null ? record.value() : record.mtcode())
            .filter(codePoint -> codePoint != null && codePoint == value).count();
    }

    private static int findCharacter(List<MtefRecordNormalizer.CanonicalRecord> records, char value) {
        for (int index = 0; index < records.size(); index++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(index);
            Integer codePoint = record.value() != null ? record.value() : record.mtcode();
            if (record.tag() == MtefRecord.CHAR && codePoint != null && codePoint == value) return index;
        }
        return -1;
    }

    private static int sizeBefore(List<MtefRecordNormalizer.CanonicalRecord> records, int index) {
        int size = MtefRecord.FULL;
        for (int cursor = 0; cursor < index; cursor++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(cursor);
            if (record.tag() >= MtefRecord.FULL && record.tag() <= MtefRecord.SUBSYM) size = record.tag();
        }
        return size;
    }

    private static boolean isSizeRecord(int tag) {
        return tag == MtefRecord.FULL || tag == MtefRecord.SUB || tag == MtefRecord.SUB2
            || tag == MtefRecord.SYM || tag == MtefRecord.SUBSYM;
    }

    private static LaTeXNode findCommand(LaTeXNode node, String command) {
        if (node == null) return null;
        if (node.getType() == LaTeXNode.Type.COMMAND && command.equals(node.getValue())) return node;
        for (LaTeXNode child : node.getChildren()) {
            LaTeXNode found = findCommand(child, command);
            if (found != null) return found;
        }
        return null;
    }

    private static MathIRNode findAccent(MathIRNode node, String command) {
        if (node == null) return null;
        if (node.getType() == MathIRNode.Type.OVER && command.equals(node.getMetadata().get("accentCommand"))) {
            return node;
        }
        for (MathIRNode child : node.getChildren()) {
            MathIRNode found = findAccent(child, command);
            if (found != null) return found;
        }
        return null;
    }

    private static boolean hasUnsupported(MathIRNode node) {
        if (node == null) return false;
        if (node.getType() == MathIRNode.Type.UNSUPPORTED) return true;
        return node.getChildren().stream().anyMatch(MtefWidehatRegression::hasUnsupported);
    }

    private static boolean hasTemplate(MtefRecordNormalizer.NormalizationReport report, int selector) {
        return !findTemplates(report.records(), selector).isEmpty();
    }

    private static MtefRecordNormalizer.NormalizationReport render(String latex) {
        LaTeXNode ast = new LaTeXParser().parseLaTeX(latex);
        return MtefRecordNormalizer.normalize(new MtefWriter().write(ast));
    }

    private static void require(boolean condition, String message) {
        assertions++;
        if (!condition) throw new AssertionError(message);
    }
}
