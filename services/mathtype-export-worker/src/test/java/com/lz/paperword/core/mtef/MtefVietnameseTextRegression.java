package com.lz.paperword.core.mtef;

import com.lz.paperword.core.latex.LaTeXParser;
import com.lz.paperword.core.latex.LaTeXNode;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.text.Normalizer;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/** Grouped code checks for Unicode text encoded with MathType VNI font positions. */
public final class MtefVietnameseTextRegression {
    private static int assertions;

    private MtefVietnameseTextRegression() {}

    public static void main(String[] args) {
        mappingCoversStandardVietnameseVowelsAndCanonicalSequences();
        sourceAndMathIrKeepUnicode();
        writerUsesCompoundMarksOnlyInsideTextNodes();
        subscriptSizeAndNeighboringMathSurviveVniText();
        vietnameseTextKeepsBoldItalicProfilesAndRestoresScopes();
        unsupportedSansSerifVietnameseTextFailsExplicitly();
        System.out.println("MtefVietnameseTextRegression: PASS (" + assertions + " assertions)");
    }

    private static void mappingCoversStandardVietnameseVowelsAndCanonicalSequences() {
        List<Integer> tones = List.of(0, 0x0301, 0x0300, 0x0309, 0x0303, 0x0323);
        String bases = "aăâeêioôơuưy";
        int mappedVietnamese = 0;
        Map<Integer, byte[]> mapping = new TreeMap<>();
        for (boolean upper : List.of(false, true)) {
            for (int baseCodePoint : bases.codePoints().toArray()) {
                int base = upper ? Character.toUpperCase(baseCodePoint) : baseCodePoint;
                for (int tone : tones) {
                    String decomposed = new String(Character.toChars(base))
                        + (tone == 0 ? "" : new String(Character.toChars(tone)));
                    String character = Normalizer.normalize(decomposed, Normalizer.Form.NFC);
                    byte[] encoded = VniTextEncoding.encode(character);
                    mapping.put(character.codePointAt(0), encoded);
                    require(encoded.length >= 1, "every standard Vietnamese vowel form needs a VNI glyph: " + character);
                    boolean nonAscii = character.codePoints().anyMatch(cp -> cp > 0x7F);
                    require(VniTextEncoding.requiresEncoding(character) == nonAscii,
                        "only non-ASCII Vietnamese forms must select VNI encoding: " + character);
                    if (nonAscii) mappedVietnamese++;
                }
            }
        }
        mapping.put((int) 'đ', VniTextEncoding.encode("đ"));
        mapping.put((int) 'Đ', VniTextEncoding.encode("Đ"));
        require(VniTextEncoding.encode("đ").length > 0 && VniTextEncoding.encode("Đ").length > 0,
            "both D-stroke letters must be mapped");
        require(mappedVietnamese + 2 == 134,
            "standard Vietnamese set must cover 132 vowel forms plus đ/Đ; got " + mappedVietnamese);
        require(mapping.size() == 146 && mappingSha256(mapping).equals(
                "97fa4804919ed0a0f932dfcba2adbe39b3a58e75d538165727e66e32c2f74fa5"),
            "all 146 mappings must match the primary VNI Windows table");

        assertBytes(new int[]{0x61, 0xE8}, VniTextEncoding.encode("ằ"), "ằ = a + one compound breve-grave glyph");
        assertBytes(new int[]{0x6F, 0xE1}, VniTextEncoding.encode("ố"), "ố = o + one compound circumflex-acute glyph");
        assertBytes(new int[]{0x79, 0xEF}, VniTextEncoding.encode("ỵ"), "ỵ uses primary VNI y + dot positions");
        assertBytes(new int[]{0x59, 0xCF}, VniTextEncoding.encode("Ỵ"), "Ỵ uses primary VNI Y + dot positions");
        assertBytes(new int[]{0x68, 0x61, 0xE8, 0x6E, 0x67, 0x20, 0x73, 0x6F, 0xE1},
            VniTextEncoding.encode("hằng số"), "hằng số must use each combined mark once");
        assertBytes(VniTextEncoding.encode("hằng số"), VniTextEncoding.encode("hằng số"),
            "NFD input must normalize to the same VNI sequence as NFC");
        require(!VniTextEncoding.requiresEncoding("alpha + 123"), "ASCII-only text must stay on its normal path");
        require(VniTextEncoding.encode("10 tấn").length == 7, "ASCII text around a Vietnamese letter must be retained");
    }

    private static void sourceAndMathIrKeepUnicode() {
        String source = "Q_{\\text{nước}} + \\text{hằng số} + \\alpha";
        LaTeXParser parser = new LaTeXParser();
        LaTeXNode ast = parser.parseLaTeX(source);
        String serializedSource = ast.toString();
        require(serializedSource.contains("nước") && serializedSource.contains("hằng số"),
            "parser AST must preserve Unicode text instead of storing VNI bytes");
        String ir = parser.dumpMathIR(source);
        require(ir.contains("nước") && ir.contains("hằng số"),
            "MathIR must preserve the original Unicode source text");
        require(ir.contains("\\alpha") || ir.contains("α"), "math commands must remain math nodes in MathIR");
    }

    private static void writerUsesCompoundMarksOnlyInsideTextNodes() {
        String latex = "\\text{hằng số} + \\alpha";
        byte[] mtef = render(latex);
        require(containsAscii(mtef, "VNI-Times"), "VNI text must bind the installed regular VNI-Times family");
        require(containsAscii(mtef, "WinANSI"), "VNI glyph positions must reference WinANSI encoding");
        MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(mtef);
        List<MtefRecordNormalizer.CanonicalRecord> char8 = report.records().stream()
            .filter(record -> record.tag() == MtefRecord.CHAR
                && (record.options() & MtefRecord.OPT_CHAR_ENC_CHAR_8) != 0)
            .toList();
        int face = char8.stream().filter(record -> Integer.valueOf(0xE8).equals(record.value()))
            .map(MtefRecordNormalizer.CanonicalRecord::typeface).findFirst().orElseThrow();
        List<MtefRecordNormalizer.CanonicalRecord> vni = report.records().stream()
            .filter(record -> record.tag() == MtefRecord.CHAR
                && java.util.Objects.equals(record.typeface(), face))
            .toList();
        int[] expected = {0x68, 0x61, 0xE8, 0x6E, 0x67, 0x20, 0x73, 0x6F, 0xE1};
        require(vni.size() == expected.length,
            "hằng số must encode exactly nine VNI glyph positions (one E8 and one E1), got " + vni.size()
                + " values=" + vni.stream().map(MtefRecordNormalizer.CanonicalRecord::value).toList());
        for (int i = 0; i < expected.length; i++) {
            MtefRecordNormalizer.CanonicalRecord character = vni.get(i);
            require(character.value() != null && character.value() == expected[i],
                "VNI text glyph position " + i + " must be " + Integer.toHexString(expected[i]));
            require(character.mtcode() != null && character.mtcode() == expected[i],
                "VNI CHAR must preserve its 8-bit MTCODE position");
            require(character.typeface() == face, "one text run must keep one explicit VNI typeface");
        }
        require(vni.stream().filter(record -> record.value() == 0xE8).count() == 1,
            "breve-grave glyph E8 must appear once");
        require(vni.stream().filter(record -> record.value() == 0xE1).count() == 1,
            "circumflex-acute glyph E1 must appear once");
        require(report.records().stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                && record.mtcode() != null && record.mtcode() == 0x03B1
                && !java.util.Objects.equals(record.typeface(), face)),
            "alpha outside text must remain a Unicode math-symbol CHAR, not enter the VNI run");

        List<Integer> decomposedGlyphs = MtefRecordNormalizer.normalize(
            render("\\text{hằng số}")).records().stream()
            .filter(record -> record.tag() == MtefRecord.CHAR
                && java.util.Objects.equals(record.typeface(), face))
            .map(MtefRecordNormalizer.CanonicalRecord::value)
            .toList();
        require(decomposedGlyphs.equals(java.util.Arrays.stream(expected).boxed().toList()),
            "NFD marks split across parser CHAR nodes must coalesce to the same VNI glyphs");
    }

    private static void subscriptSizeAndNeighboringMathSurviveVniText() {
        MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(
            render("Q_{\\text{nước}} + z"));
        List<MtefRecordNormalizer.CanonicalRecord> records = report.records();
        int firstVni = findVniGlyph(records, 0x6E);
        int lastVni = findVniGlyph(records, 0x63);
        int plus = findMathCharacter(records, '+');
        int z = findMathCharacter(records, 'z');
        require(firstVni >= 0 && lastVni > firstVni, "Vietnamese subscript must emit its complete VNI run");
        require(plus > lastVni && z > plus, "operators and variables after VNI text must remain in source order");
        require(lastSizeBefore(records, firstVni) == MtefRecord.SUB,
            "VNI subscript glyphs must inherit the enclosing SUB size");
        require(lastSizeBefore(records, plus) == MtefRecord.FULL,
            "following operator must recover the parent FULL size");

        byte[] mixedStyledMtef = render("\\mathsf{x} + \\text{nước} + \\mathtt{y}");
        MtefRecordNormalizer.NormalizationReport styled = MtefRecordNormalizer.normalize(mixedStyledMtef);
        require(styled.records().stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                && record.mtcode() != null && record.mtcode() == 'x'),
            "Arial/sans-serif custom-font sibling before VNI text must survive");
        require(styled.records().stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                && record.mtcode() != null && record.mtcode() == 'y'),
            "Courier/monospace custom-font sibling after VNI text must survive");
        Integer xFace = styled.records().stream().filter(record -> record.tag() == MtefRecord.CHAR
                && Integer.valueOf((int) 'x').equals(record.mtcode()))
            .map(MtefRecordNormalizer.CanonicalRecord::typeface).findFirst().orElse(null);
        Integer yFace = styled.records().stream().filter(record -> record.tag() == MtefRecord.CHAR
                && Integer.valueOf((int) 'y').equals(record.mtcode()))
            .map(MtefRecordNormalizer.CanonicalRecord::typeface).findFirst().orElse(null);
        Integer vniFace = styled.records().stream().filter(record -> record.tag() == MtefRecord.CHAR
                && Integer.valueOf(0xF9).equals(record.value()))
            .map(MtefRecordNormalizer.CanonicalRecord::typeface).findFirst().orElse(null);
        require(xFace != null && yFace != null && vniFace != null
                && !xFace.equals(yFace) && !xFace.equals(vniFace) && !yFace.equals(vniFace),
            "Arial, Courier New, and VNI text must keep distinct explicit font indices in one formula");
        require(containsAscii(mixedStyledMtef, "Arial")
                && containsAscii(mixedStyledMtef, "Courier New"),
            "mixed formulas must define both dynamic font families alongside VNI-Times");

        byte[] romanVietnamese = render("\\mathrm{đồng+\\alpha} + \\alpha");
        require(containsAscii(romanVietnamese, "VNI-Times"),
            "Vietnamese literal inside a STYLE node such as \\mathrm must use the VNI family");
        MtefRecordNormalizer.NormalizationReport roman = MtefRecordNormalizer.normalize(romanVietnamese);
        require(roman.records().stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                && record.value() != null && record.value() == 0xF1
                && (record.options() & MtefRecord.OPT_CHAR_ENC_CHAR_8) != 0),
            "đ inside \\mathrm must use its VNI glyph position");
        require(roman.records().stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                && record.mtcode() != null && record.mtcode() == 0x03B1),
            "Greek math outside the STYLE node must remain a math symbol");
        Integer romanVniFace = roman.records().stream().filter(record -> record.tag() == MtefRecord.CHAR
                && Integer.valueOf(0xF1).equals(record.value()))
            .map(MtefRecordNormalizer.CanonicalRecord::typeface).findFirst().orElse(null);
        require(romanVniFace != null && roman.records().stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                && Integer.valueOf((int) '+').equals(record.mtcode())
                && !romanVniFace.equals(record.typeface())),
            "operators inside \\mathrm must stay math CHARs, outside the VNI text font");

        byte[] plainRoman = render("\\mathrm{kg}");
        require(!containsAscii(plainRoman, "VNI-Times"),
            "ASCII \\mathrm text must keep the existing MathType path");
        List<MtefRecordNormalizer.CanonicalRecord> plainRomanRecords =
            MtefRecordNormalizer.normalize(plainRoman).records();
        require(plainRomanRecords.stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                && record.mtcode() != null && record.mtcode() == 'k')
                && plainRomanRecords.stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                && record.mtcode() != null && record.mtcode() == 'g'),
            "ordinary \\mathrm{kg} characters must remain present");
    }

    private static void vietnameseTextKeepsBoldItalicProfilesAndRestoresScopes() {
        assertVniStyle("\\text{hằng số}", "VNI-Times", 0, "regular VNI profile");
        assertVniStyle("\\textbf{hằng số}", "VNI-Times", 1, "bold VNI profile");
        assertVniStyle("\\textit{hằng số}", "VNI Times", 2, "italic VNI profile");
        assertVniStyle("\\textit{\\textbf{hằng số}}", "VNI Times", 3,
            "italic outside bold must combine into bold italic");
        assertVniStyle("\\textbf{\\textit{hằng số}}", "VNI Times", 3,
            "bold outside italic must combine into bold italic");

        byte[] reset = render("Q_{\\textit{hằng \\textnormal{nước} số}} + \\mathsf{x} + \\mathtt{y}");
        require(fontStylesFor(reset, "VNI Times").contains(2)
                && fontStylesFor(reset, "VNI-Times").contains(0),
            "textnormal nested in italic subscript must reset to regular, then restore italic afterward");
        require(containsAscii(reset, "Arial") && containsAscii(reset, "Courier New"),
            "normal reset must restore sibling sans-serif and monospace dynamic font definitions");
        MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(reset);
        int plus = findMathCharacter(report.records(), '+');
        require(plus >= 0 && lastSizeBefore(report.records(), plus) == MtefRecord.FULL,
            "size state after nested italic text must return to the parent size");
        Integer xFace = report.records().stream().filter(record -> record.tag() == MtefRecord.CHAR
                && Integer.valueOf((int) 'x').equals(record.mtcode()))
            .map(MtefRecordNormalizer.CanonicalRecord::typeface).findFirst().orElse(null);
        Integer yFace = report.records().stream().filter(record -> record.tag() == MtefRecord.CHAR
                && Integer.valueOf((int) 'y').equals(record.mtcode()))
            .map(MtefRecordNormalizer.CanonicalRecord::typeface).findFirst().orElse(null);
        require(xFace != null && yFace != null && !xFace.equals(yFace),
            "following Arial and Courier siblings must retain distinct font references after italic scope");
    }

    private static void assertVniStyle(String latex, String family, int style, String description) {
        byte[] mtef = render(latex);
        require(containsAscii(mtef, family), description + " must use family " + family);
        require(fontStylesFor(mtef, family).contains(style),
            description + " must use MathType character style " + style);
    }

    private static List<Integer> fontStylesFor(byte[] mtef, String family) {
        java.util.ArrayList<Integer> matchingStyles = new java.util.ArrayList<>();
        byte[] name = family.getBytes(StandardCharsets.US_ASCII);
        for (int start = 0; start <= mtef.length - name.length; start++) {
            boolean matches = true;
            for (int offset = 0; offset < name.length; offset++) {
                if (mtef[start + offset] != name[offset]) {
                    matches = false;
                    break;
                }
            }
            int styleRecord = start + name.length + 1; // trailing NUL after FONT_DEF name
            if (matches && styleRecord + 2 < mtef.length
                    && Byte.toUnsignedInt(mtef[styleRecord]) == MtefRecord.FONT_STYLE_DEF) {
                matchingStyles.add(Byte.toUnsignedInt(mtef[styleRecord + 2]));
            }
        }
        return List.copyOf(matchingStyles);
    }

    private static void unsupportedSansSerifVietnameseTextFailsExplicitly() {
        try {
            render("\\mathsf{\\text{hằng số}}");
            throw new AssertionError("unsupported sans-serif VNI family must trigger formula fallback");
        } catch (VniTextEncoding.UnsupportedTextException expected) {
            assertions++;
        }
    }

    private static byte[] render(String latex) {
        LaTeXParser parser = new LaTeXParser();
        return new MtefWriter().write(parser.parseLaTeX(latex));
    }

    private static boolean containsAscii(byte[] bytes, String value) {
        byte[] needle = value.getBytes(java.nio.charset.StandardCharsets.US_ASCII);
        outer: for (int i = 0; i <= bytes.length - needle.length; i++) {
            for (int j = 0; j < needle.length; j++) if (bytes[i + j] != needle[j]) continue outer;
            return true;
        }
        return false;
    }

    private static int findVniGlyph(List<MtefRecordNormalizer.CanonicalRecord> records, int value) {
        for (int i = 0; i < records.size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if (record.tag() == MtefRecord.CHAR && record.value() != null
                    && record.value() == value
                    && record.typeface() != null && record.typeface() < 128) return i;
        }
        return -1;
    }

    private static int findMathCharacter(List<MtefRecordNormalizer.CanonicalRecord> records, char value) {
        for (int i = 0; i < records.size(); i++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(i);
            if (record.tag() == MtefRecord.CHAR && record.mtcode() != null
                    && record.mtcode() == value) return i;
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

    private static void assertBytes(int[] expected, byte[] actual, String message) {
        require(expected.length == actual.length, message + " (length)");
        for (int i = 0; i < expected.length; i++) {
            require(expected[i] == Byte.toUnsignedInt(actual[i]), message + " (byte " + i + ")");
        }
    }

    private static void assertBytes(byte[] expected, byte[] actual, String message) {
        require(java.util.Arrays.equals(expected, actual), message);
    }

    private static String mappingSha256(Map<Integer, byte[]> mapping) {
        try {
            StringBuilder canonical = new StringBuilder();
            for (Map.Entry<Integer, byte[]> entry : mapping.entrySet()) {
                if (!canonical.isEmpty()) canonical.append('\n');
                canonical.append(String.format("%04X:", entry.getKey()));
                for (byte value : entry.getValue()) canonical.append(String.format("%02X", value & 0xFF));
            }
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(
                canonical.toString().getBytes(StandardCharsets.US_ASCII));
            return java.util.HexFormat.of().formatHex(digest);
        } catch (java.security.NoSuchAlgorithmException impossible) {
            throw new AssertionError(impossible);
        }
    }

    private static void require(boolean condition, String message) {
        assertions++;
        if (!condition) throw new AssertionError(message);
    }
}
