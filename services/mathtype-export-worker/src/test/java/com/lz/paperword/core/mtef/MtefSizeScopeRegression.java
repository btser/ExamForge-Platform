package com.lz.paperword.core.mtef;

import com.lz.paperword.core.latex.LaTeXParser;
import com.lz.paperword.core.latex.LaTeXParser.FormulaStyleHints;

import java.util.ArrayList;
import java.util.List;

/** Grouped checks that MTEF character sizes follow their enclosing LaTeX scope. */
public final class MtefSizeScopeRegression {
    private static int assertions;

    private MtefSizeScopeRegression() {}

    public static void main(String[] args) {
        leadingScriptsRestoreTheEnclosingLineSize();
        annotationLinesKeepTheirSlotSizeAfterNestedScripts();
        expandableAccentsUseTheEnclosingSizeAfterTheirContentSlot();
        explicitFullSizeHintSurvivesAnArrowAndFollowingGlyph();
        explicitTenPointStyleSurvivesFractionAndScriptsThenRestoresItsSibling();
        wholeEquationSizeChangesPreferenceBaseAndKeepsNativeScriptRatios();
        System.out.println("MtefSizeScopeRegression: PASS (" + assertions + " assertions)");
    }

    private static void leadingScriptsRestoreTheEnclosingLineSize() {
        assertGlyphSize("{}^aX", 'a', 0, standard(MtefRecord.SUB), "leading superscript");
        assertGlyphSize("{}^aX", 'X', 0, standard(MtefRecord.FULL), "base after leading superscript");
        assertGlyphSize("{}_i\\mathrm{X}", 'X', 0, standard(MtefRecord.FULL), "base after leading subscript");
        assertGlyphSize("{}^{\\circ}\\mathrm{C}", 'C', 0, standard(MtefRecord.FULL), "upright C after degree");

        // The attached base belongs to the surrounding subscript LINE, not always FULL.
        assertGlyphSize("x_{{}^aC}", 'C', 0, standard(MtefRecord.SUB), "base after leading script in subscript");
        assertGlyphSize("x_{\\scriptscriptstyle {}^aC}", 'C', 0,
            standard(MtefRecord.SUB2), "base after leading script in scriptscriptstyle scope");
        assertGlyphSize("\\style{font-size:18pt}{{}^aC}", 'C', 0,
            explicit(576), "base after leading script in explicit 18pt scope");
    }

    private static void annotationLinesKeepTheirSlotSizeAfterNestedScripts() {
        for (String latex : List.of(
                "\\overset{a_i+b}{X}",
                "\\underset{a_i+b}{X}",
                "\\xLongleftarrow[a_i+b]{c_j+d}")) {
            MtefRecordNormalizer.NormalizationReport report = render(latex);
            for (char glyph : new char[] {'a', 'i', '+', 'b'}) {
                assertGlyphSize(report, glyph, 0, standard(MtefRecord.SUB), latex + " annotation " + glyph);
            }
            if (latex.startsWith("\\xLongleftarrow")) {
                for (char glyph : new char[] {'c', 'j', 'd'}) {
                    assertGlyphSize(report, glyph, 0, standard(MtefRecord.SUB), latex + " annotation " + glyph);
                }
            }
        }
    }

    private static void expandableAccentsUseTheEnclosingSizeAfterTheirContentSlot() {
        for (String latex : List.of("\\widehat{A_i}Z", "\\vec{A_i}Z")) {
            MtefRecordNormalizer.NormalizationReport report = render(latex);
            int accent = findAccent(report, latex.startsWith("\\widehat") ? 0x0302 : 0x20D7);
            require(accent >= 0, latex + " must contain its expandable accent glyph");
            assertSizeBefore(report, accent, standard(MtefRecord.FULL), latex + " accent glyph");
            assertGlyphSize(report, 'Z', 0, standard(MtefRecord.FULL), latex + " following sibling");
        }
    }

    private static void explicitFullSizeHintSurvivesAnArrowAndFollowingGlyph() {
        String latex = "\\xrightarrow{a}+z";
        LaTeXParser parser = new LaTeXParser();
        MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(
            new MtefWriter().write(parser.parseLaTeX(latex), new FormulaStyleHints(
                false, false, false, true, false, false, false, false, false, false,
                false, false, null)));
        int arrow = findAccent(report, 0x2192);
        require(arrow >= 0, "explicit-top-full arrow fixture must emit an expandable right arrow");
        SizeState hintedFull = explicit(336);
        assertSizeBefore(report, arrow, hintedFull, "arrow under explicit-top-full hint");
        assertGlyphSize(report, '+', 0, hintedFull, "following operator under explicit-top-full hint");
    }

    private static void explicitTenPointStyleSurvivesFractionAndScriptsThenRestoresItsSibling() {
        String latex = "\\style{font-size:10pt}{\\frac{x_1}{y^2}+z}+w";
        MtefRecordNormalizer.NormalizationReport report = render(latex);
        SizeState explicitTenPoints = explicit(320);

        assertGlyphSize(report, 'x', 0, explicitTenPoints, "numerator base in explicit 10pt fraction");
        assertGlyphSize(report, 'y', 0, explicitTenPoints, "denominator base in explicit 10pt fraction");
        assertGlyphSize(report, '+', 0, explicitTenPoints, "following operator inside explicit 10pt scope");
        assertGlyphSize(report, 'z', 0, explicitTenPoints, "following glyph inside explicit 10pt scope");
        assertGlyphSize(report, 'w', 0, standard(MtefRecord.FULL), "following sibling after explicit 10pt scope");

        // Ensure the fixture reaches both script contents and all explicit size records
        // remain well-formed with their payloads while the fraction template is emitted.
        require(findGlyph(report, '1') >= 0, "fraction fixture must contain its numerator subscript");
        require(findGlyph(report, '2') >= 0, "fraction fixture must contain its denominator superscript");
    }

    private static void wholeEquationSizeChangesPreferenceBaseAndKeepsNativeScriptRatios() {
        byte[] baseline = write("x_1^2");
        byte[] tenPoint = write("\\style{font-size:10pt}{x_1^2}");
        byte[] elevenPoint = write("\\style{font-size:11pt}{x_1^2}");

        List<List<Integer>> baseSizes = equationPreferenceSizes(baseline);
        List<List<Integer>> tenSizes = equationPreferenceSizes(tenPoint);
        List<List<Integer>> elevenSizes = equationPreferenceSizes(elevenPoint);
        require(baseSizes.size() >= 2 && tenSizes.size() == baseSizes.size()
                && elevenSizes.size() == baseSizes.size(),
            "whole-equation point scope must preserve the template's preference size list");
        require(baseSizes.get(0).equals(List.of(2, 1, 2, 15)),
            "unsized equation keeps the 12pt FULL preference as points");
        require(tenSizes.get(0).equals(List.of(2, 1, 0, 15)),
            "10pt whole-equation scope changes only the FULL point preference");
        require(elevenSizes.get(0).equals(List.of(2, 1, 1, 15)),
            "11pt whole-equation scope changes only the FULL point preference");
        require(baseSizes.subList(1, baseSizes.size()).equals(tenSizes.subList(1, tenSizes.size()))
                && baseSizes.subList(1, baseSizes.size()).equals(elevenSizes.subList(1, elevenSizes.size())),
            "native SUB/SUB2/SYM ratios and spacing preferences remain byte-equivalent");

        for (byte[] formula : List.of(baseline, tenPoint, elevenPoint)) {
            MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(formula);
            require(report.recordCounts().getOrDefault("SUB", 0) >= 1,
                "subscript remains encoded as native SUB so MathType applies its equation ratio");
            require(report.records().stream().anyMatch(record -> record.tag() == MtefRecord.TMPL
                    && Integer.valueOf(MtefRecord.TM_SUBSUP).equals(record.selector())),
                "combined sub/sup remains encoded as native TM_SUBSUP template");
        }
    }

    private static byte[] write(String latex) {
        return new MtefWriter().write(new LaTeXParser().parseLaTeX(latex));
    }

    /** Decode the leading size dimensions from the template-backed EQN_PREFS record. */
    private static List<List<Integer>> equationPreferenceSizes(byte[] mtef) {
        int pos = 5;
        while (pos < mtef.length && mtef[pos++] != 0) { }
        pos++; // equation options
        int preferences = -1;
        while (pos < mtef.length) {
            int tag = mtef[pos++] & 0xff;
            if (tag == 0x66) { // optional source-language metadata precedes the definitions
                if (pos >= mtef.length) break;
                pos += 1 + (mtef[pos] & 0xff);
                continue;
            }
            if (tag == MtefRecord.EQN_PREFS) {
                preferences = pos - 1;
                break;
            }
            if (tag == MtefRecord.ENCODING_DEF) {
                pos = afterNullTerminated(mtef, pos);
            } else if (tag == MtefRecord.FONT_DEF) {
                if (pos >= mtef.length) break;
                int index = mtef[pos++] & 0xff;
                if (index == 255) pos += 2;
                pos = afterNullTerminated(mtef, pos);
            } else if (tag == MtefRecord.FONT_STYLE_DEF) {
                pos += 2;
            } else {
                break;
            }
        }
        require(preferences >= 0 && preferences + 3 < mtef.length,
            "formula prefix must contain a readable EQN_PREFS record; head=" + hex(mtef, 0, Math.min(72, mtef.length)));
        int count = mtef[preferences + 2] & 0xff;
        int nibblePos = 0;
        int cursor = preferences + 3;
        List<List<Integer>> dimensions = new ArrayList<>();
        for (int dimension = 0; dimension < count; dimension++) {
            List<Integer> encoded = new ArrayList<>();
            int nibble;
            do {
                int packed = mtef[cursor + nibblePos / 2] & 0xff;
                nibble = (nibblePos & 1) == 0 ? packed >>> 4 : packed & 0x0f;
                nibblePos++;
                encoded.add(nibble);
            } while (nibble != 0x0f && cursor + nibblePos / 2 < mtef.length);
            require(nibble == 0x0f, "EQN_PREFS dimension must be terminated");
            dimensions.add(encoded);
        }
        return dimensions;
    }

    private static int afterNullTerminated(byte[] bytes, int start) {
        int end = start;
        while (end < bytes.length && bytes[end] != 0) end++;
        return Math.min(bytes.length, end + 1);
    }

    private static String hex(byte[] bytes, int start, int end) {
        StringBuilder out = new StringBuilder();
        for (int i = start; i < end; i++) out.append(String.format("%02x", bytes[i] & 0xff));
        return out.toString();
    }

    private static void assertGlyphSize(String latex, char glyph, int occurrence, SizeState expected, String label) {
        assertGlyphSize(render(latex), glyph, occurrence, expected, label);
    }

    private static void assertGlyphSize(MtefRecordNormalizer.NormalizationReport report, char glyph,
                                        int occurrence, SizeState expected, String label) {
        List<Integer> matches = new ArrayList<>();
        for (int i = 0; i < report.records().size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = report.records().get(i);
            if (record.tag() == MtefRecord.CHAR
                    && (Integer.valueOf((int) glyph).equals(record.value())
                        || Integer.valueOf((int) glyph).equals(record.mtcode()))) {
                matches.add(i);
            }
        }
        require(occurrence < matches.size(), label + " must contain glyph '" + glyph + "'");
        assertSizeBefore(report, matches.get(occurrence), expected, label);
    }

    private static int findAccent(MtefRecordNormalizer.NormalizationReport report, int codePoint) {
        for (int i = 0; i < report.records().size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = report.records().get(i);
            if (record.tag() == MtefRecord.CHAR && record.typeface() != null
                    && (record.typeface() & 0x7F) == MtefRecord.FN_EXPAND
                    && (Integer.valueOf(codePoint).equals(record.value())
                        || Integer.valueOf(codePoint).equals(record.mtcode()))) return i;
        }
        return -1;
    }

    private static int findGlyph(MtefRecordNormalizer.NormalizationReport report, char glyph) {
        for (int i = 0; i < report.records().size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = report.records().get(i);
            if (record.tag() == MtefRecord.CHAR
                    && (Integer.valueOf((int) glyph).equals(record.value())
                        || Integer.valueOf((int) glyph).equals(record.mtcode()))) return i;
        }
        return -1;
    }

    private static void assertSizeBefore(MtefRecordNormalizer.NormalizationReport report, int index,
                                         SizeState expected, String label) {
        SizeState actual = sizeBefore(report.records(), index);
        require(expected.equals(actual), label + " must be emitted at " + expected + " but was " + actual
            + "; nearby records=" + report.records().subList(Math.max(0, index - 4),
                Math.min(report.records().size(), index + 3)));
    }

    private static SizeState sizeBefore(List<MtefRecordNormalizer.CanonicalRecord> records, int index) {
        SizeState state = standard(MtefRecord.FULL);
        for (int i = 0; i < index; i++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if (record.tag() >= MtefRecord.FULL && record.tag() <= MtefRecord.SUBSYM) {
                state = standard(record.tag());
            } else if (record.tag() == MtefRecord.SIZE) {
                require(record.value() != null && record.value() > 0,
                    "every explicit SIZE record must retain a positive payload");
                state = explicit(record.value());
            }
        }
        return state;
    }

    private static SizeState standard(int tag) { return new SizeState(tag, null); }
    private static SizeState explicit(int units) { return new SizeState(MtefRecord.SIZE, units); }
    private static MtefRecordNormalizer.NormalizationReport render(String latex) {
        return MtefRecordNormalizer.normalize(new MtefWriter().write(new LaTeXParser().parseLaTeX(latex)));
    }
    private static void require(boolean condition, String message) {
        assertions++;
        if (!condition) throw new AssertionError(message);
    }

    private record SizeState(int tag, Integer explicitUnits) {}
}
