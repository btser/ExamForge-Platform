package com.lz.paperword.core.mtef;

import com.lz.paperword.core.latex.LaTeXNode;
import com.lz.paperword.core.latex.LaTeXParser;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** Code-only structural checks for combined subscript/superscript MTEF. */
public final class MtefCombinedScriptRegression {
    private static int assertions;

    private MtefCombinedScriptRegression() {}

    public static void main(String[] args) {
        Locale.setDefault(Locale.US);
        combinedScriptHasExactlyTwoDirectSlots();
        subAndSupContentStayInTheirOwnSlots();
        combinedScriptInsideFractionKeepsBaseAndSlotContent();
        nestedScriptAndFenceCasesKeepTheirStructure();
        reversedScriptOrderRemainsReadable();
        malformedThreeSlotTemplateIsRejectedDespiteNestedNulls();
        System.out.println("MtefCombinedScriptRegression: PASS (" + assertions + " assertions)");
    }

    private static void combinedScriptHasExactlyTwoDirectSlots() {
        String latex = "T_2^2";
        MtefRecordNormalizer.NormalizationReport report = render(latex);
        List<Integer> templates = findTemplates(report.records(), MtefRecord.TM_SUBSUP);
        require(templates.size() == 1, latex + " should use one combined sub/sup template");
        ScriptSlots slots = parseCombinedSlots(report.records(), templates.get(0));
        require(slots != null, latex + " TM_SUBSUP must contain exactly two direct LINE slots");
        require(!slots.subIsNull() && !slots.supIsNull(), latex + " sub and sup slots must both contain content");
        require(charsIn(report.records(), slots.subStart(), slots.subEnd()).contains("2"),
            latex + " direct subscript slot must contain 2");
        require(charsIn(report.records(), slots.supStart(), slots.supEnd()).contains("2"),
            latex + " direct superscript slot must contain 2");
        require(previousBaseChar(report.records(), templates.get(0)) == 'T',
            latex + " base T must remain outside and immediately before the combined template");
    }

    private static void subAndSupContentStayInTheirOwnSlots() {
        String latex = "x_i^n";
        MtefRecordNormalizer.NormalizationReport report = render(latex);
        List<Integer> templates = findTemplates(report.records(), MtefRecord.TM_SUBSUP);
        require(templates.size() == 1, latex + " should use one combined sub/sup template");
        ScriptSlots slots = parseCombinedSlots(report.records(), templates.get(0));
        require(slots != null, latex + " must have exactly two direct slots");
        require("i".equals(charsIn(report.records(), slots.subStart(), slots.subEnd())),
            latex + " must put i in the direct subscript slot");
        require("n".equals(charsIn(report.records(), slots.supStart(), slots.supEnd())),
            latex + " must put n in the direct superscript slot");

        String fenced = "(x+y)_i^2";
        MtefRecordNormalizer.NormalizationReport fencedReport = render(fenced);
        int template = findTemplates(fencedReport.records(), MtefRecord.TM_SUBSUP).get(0);
        ScriptSlots fencedSlots = parseCombinedSlots(fencedReport.records(), template);
        require(fencedSlots != null, fenced + " must preserve the combined script structure");
        require("i".equals(charsIn(fencedReport.records(), fencedSlots.subStart(), fencedSlots.subEnd())),
            fenced + " must keep i in the subscript slot");
        require("2".equals(charsIn(fencedReport.records(), fencedSlots.supStart(), fencedSlots.supEnd())),
            fenced + " must keep 2 in the superscript slot");
        require(previousBaseChar(fencedReport.records(), template) == ')',
            fenced + " must keep the parenthesized base outside the script template");
        require(!charsIn(fencedReport.records(), fencedSlots.subStart(), fencedSlots.supEnd()).contains("x+y"),
            fenced + " must not move the fenced base into either script slot");
    }

    private static void combinedScriptInsideFractionKeepsBaseAndSlotContent() {
        String latex = "T_3 = \\frac{T_2^2}{T_1}";
        LaTeXNode ast = new LaTeXParser().parseLaTeX(latex);
        String before = fingerprint(ast);
        MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(new MtefWriter().write(ast));
        require(before.equals(fingerprint(ast)), "fraction script serialization must not mutate the source AST");
        require(hasTemplate(report, MtefRecord.TM_FRACT), "fraction fixture must retain its fraction template");
        List<Integer> templates = findTemplates(report.records(), MtefRecord.TM_SUBSUP);
        require(templates.size() == 1, "fraction numerator T_2^2 should contain one combined script template");
        ScriptSlots slots = parseCombinedSlots(report.records(), templates.get(0));
        require(slots != null && !slots.subIsNull() && !slots.supIsNull(),
            "fraction numerator's combined template must have exactly the sub and sup slots");
        require(charsIn(report.records(), slots.subStart(), slots.subEnd()).contains("2"),
            "fraction numerator subscript 2 must stay in the sub slot");
        require(charsIn(report.records(), slots.supStart(), slots.supEnd()).contains("2"),
            "fraction numerator exponent 2 must stay in the sup slot");
        require(countChars(report.records(), 'T') >= 3,
            "T bases in equation, numerator, and denominator must all remain in the stream");
    }

    private static void nestedScriptAndFenceCasesKeepTheirStructure() {
        for (String latex : List.of("(x+y)_i^2", "\\left(x_1^2\\right)", "\\frac{a_{i}^{2}}{b_{j}^{3}}")) {
            LaTeXNode ast = new LaTeXParser().parseLaTeX(latex);
            String before = fingerprint(ast);
            MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(new MtefWriter().write(ast));
            require(before.equals(fingerprint(ast)), latex + " must not mutate the parsed AST");
            require(hasTemplate(report, MtefRecord.TM_SUBSUP), latex + " must retain combined script structure");
            for (int index : findTemplates(report.records(), MtefRecord.TM_SUBSUP)) {
                require(parseCombinedSlots(report.records(), index) != null,
                    latex + " combined script must have exactly two direct slots");
            }
        }
    }

    private static void reversedScriptOrderRemainsReadable() {
        String latex = "T^2_2";
        LaTeXNode ast = new LaTeXParser().parseLaTeX(latex);
        String before = fingerprint(ast);
        MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(new MtefWriter().write(ast));
        require(before.equals(fingerprint(ast)), "reverse-order scripts must not mutate the parsed AST");
        require(countChars(report.records(), 'T') == 1, "reverse-order script must retain base T");
        require(countChars(report.records(), '2') >= 2, "reverse-order script must retain both 2 labels");
        for (int index : findTemplates(report.records(), MtefRecord.TM_SUBSUP)) {
            require(parseCombinedSlots(report.records(), index) != null,
                "any combined template in reverse-order input must still have exactly two slots");
        }
    }

    private static void malformedThreeSlotTemplateIsRejectedDespiteNestedNulls() {
        String latex = "x_{a_i}^{b_j}";
        MtefRecordNormalizer.NormalizationReport valid = render(latex);
        int template = findTemplates(valid.records(), MtefRecord.TM_SUBSUP).get(0);
        ScriptSlots slots = parseCombinedSlots(valid.records(), template);
        require(slots != null, "valid nested-script fixture must parse its two combined slots");
        int nestedNulls = countNullLines(valid.records(), slots.subStart(), slots.subEnd())
            + countNullLines(valid.records(), slots.supStart(), slots.supEnd());
        require(nestedNulls > 0, "valid combined slots must contain nested NULL lines from their inner scripts");
        // Inserting a third direct NULL line after both slots must be rejected;
        // the nested NULL lines above remain scoped inside their own script lines.
        List<MtefRecordNormalizer.CanonicalRecord> malformed = new ArrayList<>(valid.records());
        MtefRecordNormalizer.CanonicalRecord directNull = malformed.get(slots.supEnd() + 1);
        require(directNull.tag() == MtefRecord.END, "sup slot should be followed by the template END");
        malformed.add(slots.supEnd() + 1, syntheticNullLine());
        require(parseCombinedSlots(malformed, template) == null,
            "combined-template parser must reject an extra direct NULL slot");
        require(parseCombinedSlots(valid.records(), template) != null,
            "nested NULL records inside valid slot content must not invalidate the two-slot template");
    }

    /** Reads the immediate TM_SUBSUP children: size record, sub LINE, sup LINE, END. */
    private static ScriptSlots parseCombinedSlots(List<MtefRecordNormalizer.CanonicalRecord> records, int template) {
        if (template < 0 || template >= records.size()) return null;
        int cursor = template + 1;
        while (cursor < records.size() && isSizeRecord(records.get(cursor).tag())) cursor++;
        LineSlot sub = parseDirectLine(records, cursor);
        if (sub == null) return null;
        cursor = skipAfterSlot(records, sub);
        LineSlot sup = parseDirectLine(records, cursor);
        if (sup == null) return null;
        cursor = skipAfterSlot(records, sup);
        if (cursor >= records.size() || records.get(cursor).tag() != MtefRecord.END) return null;
        return new ScriptSlots(sub.nullLine(), sub.start(), sub.end(), sup.nullLine(), sup.start(), sup.end());
    }

    private static LineSlot parseDirectLine(List<MtefRecordNormalizer.CanonicalRecord> records, int cursor) {
        while (cursor < records.size() && isSizeRecord(records.get(cursor).tag())) cursor++;
        if (cursor >= records.size()) return null;
        MtefRecordNormalizer.CanonicalRecord line = records.get(cursor);
        if (line.tag() != MtefRecord.LINE) return null;
        if (Boolean.TRUE.equals(line.nullLine())) return new LineSlot(true, cursor, cursor);
        int end = matchingEnd(records, cursor);
        return end < 0 ? null : new LineSlot(false, cursor, end);
    }

    private static int skipAfterSlot(List<MtefRecordNormalizer.CanonicalRecord> records, LineSlot slot) {
        return slot.end() + 1;
    }

    private static int countNullLines(List<MtefRecordNormalizer.CanonicalRecord> records, int start, int end) {
        int count = 0;
        for (int i = start; i <= end && i < records.size(); i++) {
            if (records.get(i).tag() == MtefRecord.LINE && Boolean.TRUE.equals(records.get(i).nullLine())) count++;
        }
        return count;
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

    private static MtefRecordNormalizer.CanonicalRecord syntheticNullLine() {
        return new MtefRecordNormalizer.CanonicalRecord(MtefRecord.LINE, "LINE", MtefRecord.OPT_LINE_NULL,
            null, null, null, null, null, null, null, true);
    }

    private static boolean isSizeRecord(int tag) {
        return tag == MtefRecord.FULL || tag == MtefRecord.SUB || tag == MtefRecord.SUB2
            || tag == MtefRecord.SYM || tag == MtefRecord.SUBSYM;
    }

    private static String charsIn(List<MtefRecordNormalizer.CanonicalRecord> records, int start, int end) {
        StringBuilder chars = new StringBuilder();
        for (int i = start; i <= end && i < records.size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if (record.tag() == MtefRecord.CHAR) {
                if (record.value() != null) chars.appendCodePoint(record.value());
                else if (record.mtcode() != null) chars.appendCodePoint(record.mtcode());
            }
        }
        return chars.toString();
    }

    private static char previousBaseChar(List<MtefRecordNormalizer.CanonicalRecord> records, int template) {
        for (int i = template - 1; i >= 0; i--) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if (record.tag() == MtefRecord.CHAR) {
                Integer value = record.value() != null ? record.value() : record.mtcode();
                return value == null ? '\0' : (char) value.intValue();
            }
            if (record.tag() == MtefRecord.LINE || record.tag() == MtefRecord.TMPL
                    || record.tag() == MtefRecord.END) return '\0';
        }
        return '\0';
    }

    private static int countChars(List<MtefRecordNormalizer.CanonicalRecord> records, char target) {
        int count = 0;
        for (MtefRecordNormalizer.CanonicalRecord record : records) {
            if (record.tag() == MtefRecord.CHAR) {
                Integer value = record.value() != null ? record.value() : record.mtcode();
                if (value != null && value == target) count++;
            }
        }
        return count;
    }

    private static List<Integer> findTemplates(List<MtefRecordNormalizer.CanonicalRecord> records, int selector) {
        List<Integer> matches = new ArrayList<>();
        for (int i = 0; i < records.size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if (record.tag() == MtefRecord.TMPL && Integer.valueOf(selector).equals(record.selector())) matches.add(i);
        }
        return matches;
    }

    private static boolean hasTemplate(MtefRecordNormalizer.NormalizationReport report, int selector) {
        return !findTemplates(report.records(), selector).isEmpty();
    }

    private static MtefRecordNormalizer.NormalizationReport render(String latex) {
        return MtefRecordNormalizer.normalize(new MtefWriter().write(new LaTeXParser().parseLaTeX(latex)));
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

    private record LineSlot(boolean nullLine, int start, int end) {}
    private record ScriptSlots(boolean subIsNull, int subStart, int subEnd,
                              boolean supIsNull, int supStart, int supEnd) {}
}
