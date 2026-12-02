package com.lz.paperword.core.mtef;

import com.lz.paperword.core.latex.LaTeXParser;
import java.util.List;

/** Grouped regression for the explicit MathType MT Extra encoding of \odot. */
public final class MtefOdotRegression {
    private static final int RAW_FN_MTEXTRA = 0x80 | MtefRecord.FN_MTEXTRA;
    private static final int RAW_FN_SYMBOL = 0x80 | MtefRecord.FN_SYMBOL;
    private static int assertions;

    private MtefOdotRegression() {}

    public static void main(String[] args) {
        odotUsesExplicitMtExtraGlyphWithoutClaimingNativeVerification();
        odotSurvivesFencesOperatorsAndScripts();
        odotDoesNotInheritVniTextTypeface();
        System.out.println("MtefOdotRegression: PASS (" + assertions + " assertions)");
    }

    private static void odotUsesExplicitMtExtraGlyphWithoutClaimingNativeVerification() {
        MtefCharMap.EncodingProfile profile = MtefCharMap.encodingProfile("\\odot");
        require(profile != null, "\\odot must resolve after generated and pinned symbol tables initialize");
        require(profile.typeface() == MtefRecord.FN_MTEXTRA,
            "\\odot must use MT Extra typeface 11");
        require(profile.mtcode() == 0x2299, "\\odot semantic MTCODE must remain U+2299");
        require(profile.bits8() == 0x65, "\\odot must use explicit MT Extra glyph position 0x65");
        require(!profile.mathTypeVerified() && profile.source() != MtefCharMap.MappingSource.PINNED_MATHTYPE,
            "the selected glyph mapping must not claim native MathType verification");

        byte[] mtef = render("\\odot");
        require(contains(mtef, new int[]{0x02, 0x04, 0x8B, 0x99, 0x22, 0x65}),
            "raw CHAR must be tag 02, CHAR8 04, MT Extra 8B, MTCODE 2299, glyph 65");
        require(!contains(mtef, new int[]{0x02, 0x00, 0x86, 0x99, 0x22}),
            "raw stream must not retain the old Symbol-font CHAR without a glyph position");

        MtefRecordNormalizer.CanonicalRecord record = onlyOdot(mtef, "\\odot");
        require(record.typeface() == RAW_FN_MTEXTRA && record.mtcode() == 0x2299
                && record.value() == 0x65
                && (record.options() & MtefRecord.OPT_CHAR_ENC_CHAR_8) != 0,
            "normalized odot record must preserve typeface, semantic code, and explicit glyph byte");
    }

    private static void odotSurvivesFencesOperatorsAndScripts() {
        MtefRecordNormalizer.CanonicalRecord fenced = onlyOdot(render("(\\odot)"), "(\\odot)");
        assertOdot(fenced, "parenthesized odot");

        MtefRecordNormalizer.NormalizationReport pair = MtefRecordNormalizer.normalize(
            render("\\odot+\\otimes"));
        MtefRecordNormalizer.CanonicalRecord odot = onlyOdot(pair, "\\odot+\\otimes");
        assertOdot(odot, "odot in operator pair");
        MtefRecordNormalizer.CanonicalRecord otimes = onlyChar(pair, 0x2297, "\\odot+\\otimes");
        require(otimes.typeface() == RAW_FN_SYMBOL && otimes.value() == 0xC4
                && (otimes.options() & MtefRecord.OPT_CHAR_ENC_CHAR_8) != 0,
            "existing pinned otimes typeface/glyph 0xC4 must remain unchanged");
        MtefCharMap.EncodingProfile otimesProfile = MtefCharMap.encodingProfile("\\otimes");
        require(otimesProfile.source() == MtefCharMap.MappingSource.PINNED_MATHTYPE
                && otimesProfile.mathTypeVerified(),
            "existing pinned native-verification metadata for otimes must remain intact");

        MtefRecordNormalizer.NormalizationReport subscript = MtefRecordNormalizer.normalize(
            render("Q_{\\odot}"));
        int odotIndex = indexOf(subscript.records(), 0x2299);
        require(odotIndex >= 0, "subscript must contain the odot CHAR");
        assertOdot(subscript.records().get(odotIndex), "subscript odot");
        require(lastSizeBefore(subscript.records(), odotIndex) == MtefRecord.SUB,
            "odot inside a subscript must keep the enclosing SUB size");
    }

    private static void odotDoesNotInheritVniTextTypeface() {
        byte[] mtef = render("\\text{nước}+\\odot");
        require(containsAscii(mtef, "VNI-Times"), "Vietnamese text should create its separate VNI family");
        MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(mtef);
        MtefRecordNormalizer.CanonicalRecord odot = onlyOdot(report, "\\text{nước}+\\odot");
        assertOdot(odot, "odot following VNI text");
        require(odot.typeface() == RAW_FN_MTEXTRA,
            "MT Extra odot must retain its standard typeface index after the explicit VNI font is allocated");
    }

    private static byte[] render(String latex) {
        return new MtefWriter().write(new LaTeXParser().parseLaTeX(latex));
    }

    private static MtefRecordNormalizer.CanonicalRecord onlyOdot(byte[] mtef, String latex) {
        return onlyOdot(MtefRecordNormalizer.normalize(mtef), latex);
    }

    private static MtefRecordNormalizer.CanonicalRecord onlyOdot(
            MtefRecordNormalizer.NormalizationReport report, String latex) {
        return onlyChar(report, 0x2299, latex);
    }

    private static MtefRecordNormalizer.CanonicalRecord onlyChar(
            MtefRecordNormalizer.NormalizationReport report, int mtcode, String latex) {
        List<MtefRecordNormalizer.CanonicalRecord> matches = report.records().stream()
            .filter(record -> record.tag() == MtefRecord.CHAR && record.mtcode() != null
                && record.mtcode() == mtcode)
            .toList();
        require(matches.size() == 1,
            latex + " must produce exactly one CHAR with MTCODE U+" + Integer.toHexString(mtcode));
        return matches.get(0);
    }

    private static void assertOdot(MtefRecordNormalizer.CanonicalRecord record, String context) {
        require(record.typeface() == RAW_FN_MTEXTRA, context + " must encode MT Extra typeface 0x8B (index 11)");
        require(record.mtcode() == 0x2299, context + " must keep semantic MTCODE U+2299");
        require(record.value() == 0x65, context + " must carry glyph position 0x65");
        require((record.options() & MtefRecord.OPT_CHAR_ENC_CHAR_8) != 0,
            context + " must set the explicit CHAR8 flag");
    }

    private static int indexOf(List<MtefRecordNormalizer.CanonicalRecord> records, int mtcode) {
        for (int i = 0; i < records.size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if (record.tag() == MtefRecord.CHAR && record.mtcode() != null && record.mtcode() == mtcode) return i;
        }
        return -1;
    }

    private static int lastSizeBefore(List<MtefRecordNormalizer.CanonicalRecord> records, int index) {
        for (int i = index - 1; i >= 0; i--) {
            int tag = records.get(i).tag();
            if (tag == MtefRecord.FULL || tag == MtefRecord.SUB || tag == MtefRecord.SUB2
                    || tag == MtefRecord.SYM || tag == MtefRecord.SUBSYM) return tag;
        }
        return -1;
    }

    private static boolean contains(byte[] haystack, int[] needle) {
        outer: for (int i = 0; i <= haystack.length - needle.length; i++) {
            for (int j = 0; j < needle.length; j++) {
                if (Byte.toUnsignedInt(haystack[i + j]) != needle[j]) continue outer;
            }
            return true;
        }
        return false;
    }

    private static boolean containsAscii(byte[] bytes, String value) {
        byte[] needle = value.getBytes(java.nio.charset.StandardCharsets.US_ASCII);
        int[] unsigned = new int[needle.length];
        for (int i = 0; i < needle.length; i++) unsigned[i] = Byte.toUnsignedInt(needle[i]);
        return contains(bytes, unsigned);
    }

    private static void require(boolean condition, String message) {
        assertions++;
        if (!condition) throw new AssertionError(message);
    }
}
