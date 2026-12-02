package com.lz.paperword.core.mtef;

import com.lz.paperword.core.latex.LaTeXNode;
import com.lz.paperword.core.latex.LaTeXParser;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** Code-only regression checks for default single extensible-arrow MTEF output. */
public final class MtefSingleArrowRegression {
    private static final String TRIAL_PROPERTY = "paperword.experimental.singleArrows";
    private static int assertions;

    private MtefSingleArrowRegression() {}

    public static void main(String[] args) {
        Locale.setDefault(Locale.US);
        singleArrowsUseExpandableTemplateByDefault();
        singleArrowsUseBothDirectArrowSlotsByDefault();
        singleArrowsPreserveLabelsAndAstByDefault();
        otherArrowFamiliesAndAliasesRemainUnchanged();
        explicitFontSizeScopesUseExpandableArrowAndRestorePayload();
        singleArrowsRestoreOuterSize();
        legacyTrialPropertyDoesNotControlEncoding();
        System.out.println("MtefSingleArrowRegression: PASS (" + assertions + " assertions)");
    }

    private static void singleArrowsUseExpandableTemplateByDefault() {
        for (String command : List.of("\\xrightarrow", "\\xleftarrow")) {
            String direction = command.equals("\\xrightarrow") ? "right" : "left";
            assertArrow(command + "{a}", direction, true, false, "short upper label");
            assertArrow(command + "[k=1]{t_A>t_B}", direction, true, true, "upper and lower labels");
            assertArrow(command + "[k=1]{}", direction, false, true, "lower label only");
        }
    }

    private static void singleArrowsPreserveLabelsAndAstByDefault() {
        for (String command : List.of("\\xrightarrow", "\\xleftarrow")) {
            for (String annotation : List.of(
                    "t_A > t_B", "a+b+c+d=e+f", "\\frac{t_{A1}}{t_{B2}}")) {
                String latex = command + "{" + annotation + "}";
                LaTeXNode ast = new LaTeXParser().parseLaTeX(latex);
                String before = fingerprint(ast);
                MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(
                    renderAst(ast, null));
                require(before.equals(fingerprint(ast)), latex + " must not mutate its source AST");
                require(hasTemplate(report, MtefRecord.TM_ARROW), latex + " must emit TM_ARROW");
                assertAnnotationContent(report, ast, latex);
                if (annotation.contains("\\frac")) {
                    require(hasTemplate(report, MtefRecord.TM_FRACT), latex + " must retain the fraction template");
                    require(hasTemplate(report, MtefRecord.TM_SUB) || hasTemplate(report, MtefRecord.TM_SUBSUP),
                        latex + " must retain subscript templates");
                }
            }
        }
    }

    private static void singleArrowsUseBothDirectArrowSlotsByDefault() {
        for (String command : List.of("\\xrightarrow", "\\xleftarrow")) {
            String direction = command.equals("\\xrightarrow") ? "right" : "left";
            assertDirectArrowSlots(command + "{t_A>t_B}", direction, true, false);
            assertDirectArrowSlots(command + "[k=1]{}", direction, false, true);
            assertDirectArrowSlots(command + "[k=1]{\\frac{t_{A1}}{t_{B2}}}", direction, true, true);
        }

        // A NULL LINE inside a label's fraction/subscript must not masquerade
        // as the arrow's direct lower slot. Remove that direct slot deliberately
        // and ensure this structural check rejects the resulting malformed tree.
        String latex = "\\xrightarrow{\\frac{t_{A1}}{t_{B2}}}";
        MtefRecordNormalizer.NormalizationReport valid = render(latex);
        List<MtefRecordNormalizer.CanonicalRecord> missingBottom = new ArrayList<>(valid.records());
        int arrowIndex = findTemplateIndex(missingBottom, MtefRecord.TM_ARROW);
        ArrowSlots parsed = parseArrowSlots(missingBottom, arrowIndex);
        require(parsed != null && parsed.slotKinds().equals(List.of("LINE", "NULL")),
            "upper-only fraction arrow must expose its direct NULL lower slot");
        missingBottom.remove(parsed.directNullSlotIndex());
        require(parseArrowSlots(missingBottom, findTemplateIndex(missingBottom, MtefRecord.TM_ARROW)) == null,
            "missing direct arrow NULL slot must fail even when annotation internals contain null lines");
    }

    private static void assertDirectArrowSlots(String latex, String direction,
                                                boolean hasTop, boolean hasBottom) {
        MtefRecordNormalizer.NormalizationReport report = render(latex);
        int arrowIndex = findTemplateIndex(report.records(), MtefRecord.TM_ARROW);
        ArrowSlots slots = parseArrowSlots(report.records(), arrowIndex);
        require(slots != null, latex + " must contain exactly two direct arrow slots and the expandable glyph");
        require(slots.slotKinds().equals(List.of(hasTop ? "LINE" : "NULL", hasBottom ? "LINE" : "NULL")),
            latex + " direct slot shape must match top/bottom annotation presence: " + slots.slotKinds());
        int expectedGlyph = "left".equals(direction) ? 0x2190 : 0x2192;
        MtefRecordNormalizer.CanonicalRecord glyph = report.records().get(slots.glyphIndex());
        require(glyph.typeface() != null && (glyph.typeface() & 0x7F) == MtefRecord.FN_EXPAND
                && (Integer.valueOf(expectedGlyph).equals(glyph.value())
                    || Integer.valueOf(expectedGlyph).equals(glyph.mtcode())),
            latex + " must place the matching expandable glyph after the two direct slots");
    }

    /** Parses just the TM_ARROW's immediate child list from flat canonical records. */
    private static ArrowSlots parseArrowSlots(List<MtefRecordNormalizer.CanonicalRecord> records,
                                              int arrowIndex) {
        if (arrowIndex < 0) return null;
        int cursor = arrowIndex + 1;
        List<String> slotKinds = new ArrayList<>(2);
        int directNull = -1;
        for (int slot = 0; slot < 2; slot++) {
            cursor = skipSizeRecords(records, cursor);
            if (cursor >= records.size()) return null;
            MtefRecordNormalizer.CanonicalRecord child = records.get(cursor);
            if (child.tag() != MtefRecord.LINE) return null;
            if (Boolean.TRUE.equals(child.nullLine())) {
                slotKinds.add("NULL");
                directNull = cursor++;
            } else {
                slotKinds.add("LINE");
                int end = matchingEnd(records, cursor);
                if (end < 0) return null;
                cursor = end + 1;
            }
        }
        cursor = skipSizeRecords(records, cursor);
        if (cursor >= records.size()) return null;
        MtefRecordNormalizer.CanonicalRecord glyph = records.get(cursor);
        if (glyph.tag() != MtefRecord.CHAR || glyph.typeface() == null
                || (glyph.typeface() & 0x7F) != MtefRecord.FN_EXPAND
                || !(Integer.valueOf(0x2190).equals(glyph.value()) || Integer.valueOf(0x2190).equals(glyph.mtcode())
                    || Integer.valueOf(0x2192).equals(glyph.value()) || Integer.valueOf(0x2192).equals(glyph.mtcode()))) {
            return null;
        }
        int glyphIndex = cursor;
        cursor++;
        if (cursor >= records.size() || records.get(cursor).tag() != MtefRecord.END) return null;
        return new ArrowSlots(List.copyOf(slotKinds), directNull, glyphIndex);
    }

    private static int skipSizeRecords(List<MtefRecordNormalizer.CanonicalRecord> records, int cursor) {
        while (cursor < records.size()) {
            int tag = records.get(cursor).tag();
            if (tag != MtefRecord.FULL && tag != MtefRecord.SUB && tag != MtefRecord.SUB2
                    && tag != MtefRecord.SYM && tag != MtefRecord.SUBSYM && tag != MtefRecord.SIZE) break;
            cursor++;
        }
        return cursor;
    }

    private static int matchingEnd(List<MtefRecordNormalizer.CanonicalRecord> records, int start) {
        int depth = 0;
        for (int i = start; i < records.size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if ((record.tag() == MtefRecord.LINE && !Boolean.TRUE.equals(record.nullLine()))
                    || record.tag() == MtefRecord.TMPL || record.tag() == MtefRecord.PILE
                    || record.tag() == MtefRecord.MATRIX || record.tag() == MtefRecord.EMBELL) {
                depth++;
            } else if (record.tag() == MtefRecord.END && --depth == 0) {
                return i;
            }
        }
        return -1;
    }

    private static int findTemplateIndex(List<MtefRecordNormalizer.CanonicalRecord> records, int selector) {
        for (int i = 0; i < records.size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if (record.tag() == MtefRecord.TMPL && Integer.valueOf(selector).equals(record.selector())) return i;
        }
        return -1;
    }

    private record ArrowSlots(List<String> slotKinds, int directNullSlotIndex, int glyphIndex) {}

    private static void otherArrowFamiliesAndAliasesRemainUnchanged() {
        for (String latex : List.of(
                "\\xlongrightarrow{a}", "\\xlongleftarrow{a}", "\\xLongleftarrow{a}",
                "\\xLongrightarrow{a}", "\\xleftrightarrow{a}", "\\xLeftrightarrow{a}", "\\xlongequal{a}")) {
            MtefRecordNormalizer.NormalizationReport report = render(latex);
            require(!hasTemplate(report, MtefRecord.TM_ARROW),
                latex + " is outside the single-arrow scope and must not use TM_ARROW");
        }

        for (String command : List.of("\\xrightarrow", "\\xleftarrow")) {
            MtefRecordNormalizer.NormalizationReport empty = render(command + "{}");
            require(!hasTemplate(empty, MtefRecord.TM_ARROW),
                command + " with no visible annotation must keep the fixed glyph path");
        }
    }

    private static void singleArrowsRestoreOuterSize() {
        for (String latex : List.of(
                "x+\\xrightarrow{t_A>t_B}+z",
                "x^{\\xrightarrow{\\frac{a_1}{b_2}}}+z",
                "x_{\\xleftarrow{a_1}}+z")) {
            MtefRecordNormalizer.NormalizationReport report = render(latex);
            require(hasTemplate(report, MtefRecord.TM_ARROW), latex + " must emit the default expandable arrow");
            int plusAfterArrow = findCharAfterTemplate(report, MtefRecord.TM_ARROW, '+');
            require(plusAfterArrow >= 0, latex + " must keep the following operator after the arrow");
            int previousSize = sizeImmediatelyBefore(report, plusAfterArrow);
            require(previousSize == MtefRecord.FULL,
                latex + " must restore the surrounding FULL size before the following plus");
        }

        String nested = "x^{\\xrightarrow{a}+q}+z";
        MtefRecordNormalizer.NormalizationReport nestedReport = render(nested);
        List<Integer> pluses = findCharsAfterTemplate(nestedReport, MtefRecord.TM_ARROW, '+');
        require(pluses.size() >= 2, "nested arrow fixture must retain both inner and outer plus signs");
        require(sizeImmediatelyBefore(nestedReport, pluses.get(0)) == MtefRecord.SUB,
            "arrow inside a superscript must restore the enclosing SUB size before the inner plus");
        require(sizeImmediatelyBefore(nestedReport, pluses.get(1)) == MtefRecord.FULL,
            "closing the superscript must restore FULL before the outer plus");
    }

    private static void explicitFontSizeScopesUseExpandableArrowAndRestorePayload() {
        for (String latex : List.of(
                "{\\large \\xrightarrow{a}}+z",
                "{\\small \\xleftarrow{t_A>t_B}}+q",
                "\\style{font-size:18pt}{\\xrightarrow{a_i+b}}+z")) {
            MtefRecordNormalizer.NormalizationReport report = render(latex);
            require(hasTemplate(report, MtefRecord.TM_ARROW),
                latex + " must use the expandable TM_ARROW inside explicit font-size scopes");
            require(!hasTemplate(report, MtefRecord.TM_LIM),
                latex + " must not fall back to the fixed-width TM_LIM template");
            int arrowIndex = findTemplateIndex(report.records(), MtefRecord.TM_ARROW);
            ArrowSlots slots = parseArrowSlots(report.records(), arrowIndex);
            require(slots != null, latex + " must retain the direct two-slot arrow structure");
            SizeState arrowSize = sizeBefore(report.records(), slots.glyphIndex());
            if (latex.contains("18pt")) {
                require(arrowSize.equals(new SizeState(MtefRecord.SIZE, 576)),
                    latex + " must preserve the explicit 18pt size payload on the arrow glyph; got " + arrowSize);
            }
            int trailingPlus = findChar(report, '+', slots.glyphIndex() + 2);
            require(trailingPlus >= 0, latex + " must retain the sibling following the arrow");
            require(sizeBefore(report.records(), trailingPlus).equals(new SizeState(MtefRecord.FULL, null)),
                latex + " must restore the outer size after leaving the explicit scope");
        }
    }

    private static SizeState sizeBefore(List<MtefRecordNormalizer.CanonicalRecord> records, int index) {
        SizeState state = new SizeState(MtefRecord.FULL, null);
        for (int i = 0; i < index; i++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if (record.tag() >= MtefRecord.FULL && record.tag() <= MtefRecord.SUBSYM) {
                state = new SizeState(record.tag(), null);
            } else if (record.tag() == MtefRecord.SIZE) {
                require(record.value() != null && record.value() > 0,
                    "every explicit SIZE record must keep its payload");
                state = new SizeState(MtefRecord.SIZE, record.value());
            }
        }
        return state;
    }

    private record SizeState(int tag, Integer explicitUnits) {}

    private static void legacyTrialPropertyDoesNotControlEncoding() {
        String latex = "\\xrightarrow{t_A>t_B}";
        byte[] defaultBytes = renderBytes(latex, null);
        MtefRecordNormalizer.NormalizationReport defaultReport = MtefRecordNormalizer.normalize(defaultBytes);
        require(hasTemplate(defaultReport, MtefRecord.TM_ARROW),
            "default mode must use the expandable TM_ARROW encoding");
        require(!hasTemplate(defaultReport, MtefRecord.TM_LIM),
            "default mode must not retain the fixed-width TM_LIM encoding");
        assertDirectArrowSlots(latex, "right", true, false);

        for (String staleValue : List.of("true", "false", "1", "", "yes")) {
            require(java.util.Arrays.equals(defaultBytes, renderBytes(latex, staleValue)),
                "legacy experimental property value '" + staleValue + "' must not control default output");
        }
        String leftLatex = "\\xleftarrow{t_A>t_B}";
        MtefRecordNormalizer.NormalizationReport leftDefault = render(leftLatex);
        require(hasTemplate(leftDefault, MtefRecord.TM_ARROW)
                && !hasTemplate(leftDefault, MtefRecord.TM_LIM),
            "default left arrows must use TM_ARROW");
        assertDirectArrowSlots(leftLatex, "left", true, false);
    }

    private static void assertArrow(String latex, String direction,
                                    boolean hasTop, boolean hasBottom, String label) {
        MtefRecordNormalizer.NormalizationReport report = render(latex);
        MtefRecordNormalizer.CanonicalRecord arrow = onlyTemplate(report, MtefRecord.TM_ARROW, latex);
        int expectedDirection = "left".equals(direction) ? MtefRecord.TV_AR_LEFT : MtefRecord.TV_AR_RIGHT;
        int expectedVariation = MtefRecord.TV_AR_SINGLE | expectedDirection
            | (hasTop ? MtefRecord.TV_AR_TOP : 0)
            | (hasBottom ? MtefRecord.TV_AR_BOTTOM : 0);
        require(Integer.valueOf(expectedVariation).equals(arrow.variation()),
            latex + " must have the expected single-arrow direction and label slots; variation=" + arrow.variation());
        require(!hasTemplate(report, MtefRecord.TM_LIM), latex + " must not use the fixed-width limit template");
        int expectedGlyph = "left".equals(direction) ? 0x2190 : 0x2192;
        require(report.records().stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                    && record.typeface() != null
                    && (record.typeface() & 0x7F) == MtefRecord.FN_EXPAND
                    && (Integer.valueOf(expectedGlyph).equals(record.value())
                        || Integer.valueOf(expectedGlyph).equals(record.mtcode()))),
            latex + " must encode an expandable " + direction + " arrow glyph");
    }

    private static void assertAnnotationContent(MtefRecordNormalizer.NormalizationReport report,
                                                LaTeXNode ast, String latex) {
        List<Integer> expected = new ArrayList<>();
        collectCharacterNodes(ast, expected);
        List<Integer> actual = new ArrayList<>();
        for (MtefRecordNormalizer.CanonicalRecord record : report.records()) {
            if (record.tag() != MtefRecord.CHAR) continue;
            Integer value = record.value() != null ? record.value() : record.mtcode();
            if (value != null) actual.add(value);
        }
        java.util.Map<Integer, Integer> expectedCounts = counts(expected);
        java.util.Map<Integer, Integer> actualCounts = counts(actual);
        expectedCounts.forEach((code, count) -> require(actualCounts.getOrDefault(code, 0) >= count,
            latex + " must preserve AST character U+" + Integer.toHexString(code)
                + " in MTEF; expected at least " + count + ", emitted=" + actual));
    }

    private static java.util.Map<Integer, Integer> counts(List<Integer> values) {
        java.util.Map<Integer, Integer> result = new java.util.HashMap<>();
        for (int value : values) result.merge(value, 1, Integer::sum);
        return result;
    }

    private static void collectCharacterNodes(LaTeXNode node, List<Integer> result) {
        if (node.getType() == LaTeXNode.Type.CHAR && node.getValue() != null) {
            node.getValue().codePoints().forEach(result::add);
        }
        for (LaTeXNode child : node.getChildren()) collectCharacterNodes(child, result);
    }

    private static int findCharAfterTemplate(MtefRecordNormalizer.NormalizationReport report,
                                             int template, char character) {
        List<Integer> found = findCharsAfterTemplate(report, template, character);
        return found.isEmpty() ? -1 : found.get(0);
    }

    private static int findChar(MtefRecordNormalizer.NormalizationReport report, char character, int from) {
        for (int i = Math.max(0, from); i < report.records().size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = report.records().get(i);
            if (record.tag() == MtefRecord.CHAR
                    && (Integer.valueOf((int) character).equals(record.value())
                        || Integer.valueOf((int) character).equals(record.mtcode()))) return i;
        }
        return -1;
    }

    private static List<Integer> findCharsAfterTemplate(MtefRecordNormalizer.NormalizationReport report,
                                                        int template, char character) {
        List<Integer> found = new ArrayList<>();
        boolean seenArrow = false;
        for (int i = 0; i < report.records().size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = report.records().get(i);
            if (record.tag() == MtefRecord.TMPL && Integer.valueOf(template).equals(record.selector())) seenArrow = true;
            if (seenArrow && record.tag() == MtefRecord.CHAR
                    && (Integer.valueOf((int) character).equals(record.value())
                        || Integer.valueOf((int) character).equals(record.mtcode()))) found.add(i);
        }
        return found;
    }

    private static int sizeImmediatelyBefore(MtefRecordNormalizer.NormalizationReport report, int index) {
        for (int i = index - 1; i >= 0; i--) {
            MtefRecordNormalizer.CanonicalRecord record = report.records().get(i);
            if (record.tag() == MtefRecord.FULL || record.tag() == MtefRecord.SUB
                    || record.tag() == MtefRecord.SUB2 || record.tag() == MtefRecord.SYM
                    || record.tag() == MtefRecord.SUBSYM) return record.tag();
        }
        return -1;
    }

    private static MtefRecordNormalizer.CanonicalRecord onlyTemplate(
            MtefRecordNormalizer.NormalizationReport report, int template, String label) {
        List<MtefRecordNormalizer.CanonicalRecord> matches = report.records().stream()
            .filter(record -> record.tag() == MtefRecord.TMPL
                && Integer.valueOf(template).equals(record.selector())).toList();
        require(matches.size() == 1, label + " must contain exactly one requested template; found " + matches);
        return matches.get(0);
    }

    private static boolean hasTemplate(MtefRecordNormalizer.NormalizationReport report, int template) {
        return report.records().stream().anyMatch(record -> record.tag() == MtefRecord.TMPL
            && Integer.valueOf(template).equals(record.selector()));
    }

    private static MtefRecordNormalizer.NormalizationReport render(String latex) {
        return MtefRecordNormalizer.normalize(renderBytes(latex, null));
    }

    private static byte[] renderBytes(String latex, String trialValue) {
        return renderAst(new LaTeXParser().parseLaTeX(latex), trialValue);
    }

    private static byte[] renderAst(LaTeXNode ast, String trialValue) {
        String previous = System.getProperty(TRIAL_PROPERTY);
        try {
            if (trialValue == null) System.clearProperty(TRIAL_PROPERTY);
            else System.setProperty(TRIAL_PROPERTY, trialValue);
            return new MtefWriter().write(ast);
        } finally {
            if (previous == null) System.clearProperty(TRIAL_PROPERTY);
            else System.setProperty(TRIAL_PROPERTY, previous);
        }
    }

    private static String fingerprint(LaTeXNode node) {
        StringBuilder value = new StringBuilder(node.getType().name()).append('(').append(node.getValue())
            .append(',').append(new java.util.TreeMap<>(node.getMetadata())).append(')');
        for (LaTeXNode child : node.getChildren()) value.append('[').append(fingerprint(child)).append(']');
        return value.toString();
    }

    private static void require(boolean condition, String message) {
        assertions++;
        if (!condition) throw new AssertionError(message);
    }
}
