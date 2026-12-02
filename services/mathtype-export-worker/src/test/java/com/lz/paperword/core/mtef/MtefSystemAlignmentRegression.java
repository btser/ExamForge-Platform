package com.lz.paperword.core.mtef;

import com.lz.paperword.core.latex.LaTeXNode;
import com.lz.paperword.core.latex.LaTeXParser;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.TreeMap;
import java.util.function.Consumer;

/**
 * Dependency-free regression harness for horizontal alignment in system
 * matrices. It checks serialized MTEF records, without invoking MathType or
 * Word's native renderer.
 */
public final class MtefSystemAlignmentRegression {
    private static final String CASES = "\\begin{cases}x&=1\\\\y&=2\\end{cases}";
    private static final String BRACED_ALIGNED =
        "\\left\\{\\begin{aligned}x&=1\\\\y&=2\\end{aligned}\\right.";
    private static final String MULTIPAIR_BRACED_ALIGNED =
        "\\left\\{\\begin{aligned}x&=1&y&=2\\\\z&=3&w&=4\\end{aligned}\\right.";
    private static final String ALIGNED =
        "\\begin{aligned}x&=1\\\\y&=2\\end{aligned}";
    private static final String COMPACT_CASES =
        "\\begin{cases}\\displaystyle \\frac{x_{1}^{2}}{\\sqrt{y}}\\,\\mathrm{kg}"
            + "\\\\z_{2}+\\frac{a}{b}\\end{cases}";
    private static final String COMPACT_BRACED_ALIGNED =
        "\\left\\{\\begin{aligned}&\\displaystyle \\frac{x_{1}^{2}}{\\sqrt{y}}"
            + "\\,\\mathrm{kg}\\\\&z_{2}+\\frac{a}{b}\\end{aligned}\\right.";
    private static final String COMPACT_BRACED_ALIGN =
        "\\left\\{\\begin{align}&\\displaystyle \\frac{x_{1}^{2}}{\\sqrt{y}}"
            + "\\,\\mathrm{kg}\\\\&z_{2}+\\frac{a}{b}\\end{align}\\right.";
    private static final String PIECEWISE_CASES =
        "\\begin{cases}x&x>0\\\\-x&x<0\\end{cases}";
    private static int assertionCount;

    private MtefSystemAlignmentRegression() {}

    public static void main(String[] args) {
        Locale.setDefault(Locale.US);
        casesDefaultLeftAlignment();
        piecewiseCasesKeepExpressionAndConditionColumns();
        braceConvertedAlignedMulticolumnKeepsCenterFallback();
        compactOneColumnSystemsPreserveExpressions();
        compactLeadingEmptyCellIsCollapsedWithoutReordering();
        mixedAlignedColumnsKeepCenterAlignment();
        malformedSystemAlignmentFallsBackSafely();
        unbracedAlignedKeepsRulerPile();
        ordinaryMatrixAndArrayStayUnchanged();
        System.out.println("MtefSystemAlignmentRegression: PASS (" + assertionCount + " assertions)");
    }

    private static void casesDefaultLeftAlignment() {
        MtefRecordNormalizer.NormalizationReport report = render(CASES, root -> {});
        MtefRecordNormalizer.CanonicalRecord matrix = onlyMatrix(report, "cases must serialize as one MATRIX");
        require(Integer.valueOf(0).equals(matrix.matrixHorizontalAlignment()),
            "parsed cases with default ll columns must emit left-aligned MATRIX (hjust=0)");
        require(Integer.valueOf(1).equals(matrix.columns()),
            "cases whose second cell is a relation must compact to one content column");
        assertBraceAndContents(report, "cases");
    }

    private static void piecewiseCasesKeepExpressionAndConditionColumns() {
        MtefRecordNormalizer.NormalizationReport report = render(PIECEWISE_CASES, root -> {});
        MtefRecordNormalizer.CanonicalRecord matrix = onlyMatrix(report,
            "piecewise cases must serialize as one MATRIX");
        require(Integer.valueOf(2).equals(matrix.columns()),
            "piecewise expression-condition rows must retain two distinct MATRIX columns");
        require(Integer.valueOf(1).equals(matrix.matrixHorizontalAlignment()),
            "piecewise cases with two content columns must retain the existing center fallback");
        assertCharacterOrder(report, "piecewise cases", 'x', 'x', '>', '0', '-', 'x', 'x', '<', '0');
    }

    private static void compactOneColumnSystemsPreserveExpressions() {
        assertCompactSourceFeatures(COMPACT_CASES, "compact cases");
        assertCompactSourceFeatures(COMPACT_BRACED_ALIGNED, "compact brace-aligned");
        assertCompactSourceFeatures(COMPACT_BRACED_ALIGN, "compact brace-align");

        MtefRecordNormalizer.NormalizationReport cases = render(COMPACT_CASES, root -> {});
        assertCompactLeftMatrix(cases, "compact cases");
        assertStructuredExpression(cases, "compact cases");

        MtefRecordNormalizer.NormalizationReport aligned = render(COMPACT_BRACED_ALIGNED, root -> {});
        assertCompactLeftMatrix(aligned, "compact brace-aligned");
        assertStructuredExpression(aligned, "compact brace-aligned");

        MtefRecordNormalizer.NormalizationReport align = render(COMPACT_BRACED_ALIGN, root -> {});
        assertCompactLeftMatrix(align, "compact brace-align");
        assertStructuredExpression(align, "compact brace-align");
    }

    private static void assertCompactLeftMatrix(
            MtefRecordNormalizer.NormalizationReport report, String label) {
        MtefRecordNormalizer.CanonicalRecord matrix = onlyMatrix(report,
            label + " must serialize as one MATRIX");
        require(Integer.valueOf(2).equals(matrix.rows()), label + " must keep both rows");
        require(Integer.valueOf(1).equals(matrix.columns()),
            label + " must compact to one content column");
        require(Integer.valueOf(0).equals(matrix.matrixHorizontalAlignment()),
            label + " must emit left-aligned MATRIX (hjust=0)");
        require(hasTemplate(report, MtefRecord.TM_BRACE), label + " must preserve its brace template");
        require(!report.recordCounts().containsKey("PILE"), label + " must not retain a PILE");
    }

    private static void assertStructuredExpression(
            MtefRecordNormalizer.NormalizationReport report, String label) {
        require(hasTemplate(report, MtefRecord.TM_FRACT), label + " must preserve fraction templates");
        require(hasTemplate(report, MtefRecord.TM_ROOT), label + " must preserve root templates");
        require(hasTemplate(report, MtefRecord.TM_SUBSUP),
            label + " must preserve combined subscript/superscript templates");
        List<MtefRecordNormalizer.CanonicalRecord> uprightK = report.records().stream()
            .filter(record -> record.tag() == MtefRecord.CHAR
                && Integer.valueOf((int) 'k').equals(record.mtcode())
            ).toList();
        require(uprightK.stream().anyMatch(record ->
                record.typeface() != null
                    && (record.typeface() & 0x7f) == MtefRecord.FN_TEXT),
            label + " must preserve upright text font encoding; records=" + uprightK);
        assertCharacterOrder(report, label, 'x', '1', '2', 'y', 'k', 'g', 'z', '2', 'a', 'b');
    }

    private static void compactLeadingEmptyCellIsCollapsedWithoutReordering() {
        LaTeXNode parsed = new LaTeXParser().parseLaTeX(COMPACT_BRACED_ALIGNED);
        require(hasLeadingEmptyCell(parsed, "aligned"),
            "compact aligned input fixture must contain an explicit leading empty cell");
        MtefRecordNormalizer.NormalizationReport report = render(COMPACT_BRACED_ALIGNED, root -> {});
        assertStructuredExpression(report, "compact aligned with leading empty cell");

        MtefRecordNormalizer.CanonicalRecord matrix = onlyMatrix(report,
            "compact aligned with leading empty cell must have one MATRIX");
        require(Integer.valueOf(1).equals(matrix.columns()),
            "leading empty cell must not introduce an extra serialized MATRIX column");
        assertCharacterOrder(report, "leading-empty compact aligned", 'x', '1', '2', 'y', 'k', 'g', 'z', '2');

        MtefRecordNormalizer.NormalizationReport differentInputAlignment = render(
            COMPACT_BRACED_ALIGNED, root -> setColumnSpec(root, "aligned", "rr"));
        require(report.canonicalSignature().equals(differentInputAlignment.canonicalSignature()),
            "compacting the same expression with a different input column spec must preserve every MTEF content record");
    }

    private static void braceConvertedAlignedMulticolumnKeepsCenterFallback() {
        assertBraceAlignedSpec("llll");
        assertBraceAlignedSpec("rrrr");
        assertBraceAlignedSpec("cccc");
    }

    private static void assertBraceAlignedSpec(String columnSpec) {
        MtefRecordNormalizer.NormalizationReport report = render(MULTIPAIR_BRACED_ALIGNED,
            root -> setColumnSpec(root, "aligned", columnSpec));
        MtefRecordNormalizer.CanonicalRecord matrix = onlyMatrix(report,
            "one-sided brace around aligned must convert to one MATRIX");
        require(Integer.valueOf(1).equals(matrix.matrixHorizontalAlignment()),
            "brace-converted multicolumn aligned " + columnSpec + " must retain MATRIX center fallback"
                + ", got " + matrix.matrixHorizontalAlignment());
        require(hasTemplate(report, MtefRecord.TM_BRACE),
            "brace-converted aligned must preserve its left brace template");
        assertEquationContents(report, "brace-converted aligned");
        require(!report.recordCounts().containsKey("PILE"),
            "brace-converted aligned MATRIX content must not retain a ruler-backed PILE");
    }

    private static void mixedAlignedColumnsKeepCenterAlignment() {
        MtefRecordNormalizer.NormalizationReport report = render(MULTIPAIR_BRACED_ALIGNED,
            root -> setColumnSpec(root, "aligned", "rlrl"));
        MtefRecordNormalizer.CanonicalRecord matrix = onlyMatrix(report,
            "mixed aligned columns must still serialize as MATRIX inside the brace");
        require(Integer.valueOf(1).equals(matrix.matrixHorizontalAlignment()),
            "mixed rl columns must retain the previous center fallback (hjust=1)");
        require(hasTemplate(report, MtefRecord.TM_BRACE),
            "mixed brace-converted aligned must preserve its left brace");
        assertEquationContents(report, "mixed brace-converted aligned");
    }

    private static void malformedSystemAlignmentFallsBackSafely() {
        MtefRecordNormalizer.NormalizationReport malformedSpec = render(CASES, root -> {
            setColumnSpec(root, "cases", "l?");
            setColumnCount(root, "cases", "3");
        });
        MtefRecordNormalizer.CanonicalRecord malformedMatrix = onlyMatrix(malformedSpec,
            "cases with malformed column spec must still serialize as MATRIX");
        require(Integer.valueOf(1).equals(malformedMatrix.matrixHorizontalAlignment()),
            "malformed cases column spec must retain the previous center fallback");
        assertBraceAndContents(malformedSpec, "malformed-spec cases");

        MtefRecordNormalizer.NormalizationReport mismatchedCount = render(BRACED_ALIGNED, root -> {
            setColumnSpec(root, "aligned", "ll");
            setColumnCount(root, "aligned", "3");
        });
        MtefRecordNormalizer.CanonicalRecord mismatchedMatrix = onlyMatrix(mismatchedCount,
            "brace-converted aligned with mismatched spec/count must still serialize as MATRIX");
        require(Integer.valueOf(1).equals(mismatchedMatrix.matrixHorizontalAlignment()),
            "column spec whose effective width differs from MATRIX column count must fall back to center");
        require(hasTemplate(mismatchedCount, MtefRecord.TM_BRACE),
            "mismatched brace-converted aligned must preserve its left brace");
        assertEquationContents(mismatchedCount, "mismatched brace-converted aligned");
    }

    private static void unbracedAlignedKeepsRulerPile() {
        MtefRecordNormalizer.NormalizationReport report = render(ALIGNED, root -> {});
        require(report.recordCounts().getOrDefault("PILE", 0) > 0,
            "standalone aligned must continue to use a ruler-backed PILE");
        require(report.recordCounts().getOrDefault("MATRIX", 0) == 0,
            "standalone aligned must not be changed into a MATRIX");
        assertEquationContents(report, "standalone aligned");

        MtefRecordNormalizer.NormalizationReport compact = render(
            "\\begin{aligned}a\\\\b\\end{aligned}", root -> {});
        MtefRecordNormalizer.CanonicalRecord compactMatrix = onlyMatrix(compact,
            "unbraced one-column aligned must keep its existing MATRIX representation");
        require(Integer.valueOf(2).equals(compactMatrix.matrixHorizontalAlignment()),
            "unbraced one-column aligned must retain its existing right alignment");
        require(!hasTemplate(compact, MtefRecord.TM_BRACE),
            "unbraced one-column aligned must not acquire a brace template");
        assertCharacterOrder(compact, "unbraced one-column aligned", 'a', 'b');
    }

    private static void ordinaryMatrixAndArrayStayUnchanged() {
        MtefRecordNormalizer.NormalizationReport matrixReport = render(
            "\\begin{matrix}x&1\\\\y&2\\end{matrix}", root -> {});
        MtefRecordNormalizer.CanonicalRecord matrix = onlyMatrix(matrixReport,
            "ordinary matrix must still serialize as one MATRIX");
        require(Integer.valueOf(1).equals(matrix.matrixHorizontalAlignment()),
            "ordinary matrix with implicit cc columns must remain centered");
        assertContents(matrixReport, "ordinary matrix", 'x', '1', 'y', '2');

        MtefRecordNormalizer.NormalizationReport arrayReport = render(
            "\\begin{array}{lr}x&1\\\\y&2\\end{array}", root -> {});
        MtefRecordNormalizer.CanonicalRecord array = onlyMatrix(arrayReport,
            "ordinary array must still serialize as one MATRIX");
        require(Integer.valueOf(1).equals(array.matrixHorizontalAlignment()),
            "ordinary mixed lr array must retain the previous center fallback");
        assertContents(arrayReport, "ordinary array", 'x', '1', 'y', '2');

        assertOrdinaryArrayCentered("ll");
        assertOrdinaryArrayCentered("rr");
    }

    private static void assertOrdinaryArrayCentered(String columnSpec) {
        MtefRecordNormalizer.NormalizationReport report = render(
            "\\begin{array}{" + columnSpec + "}a&b\\\\c&d\\end{array}", root -> {});
        MtefRecordNormalizer.CanonicalRecord matrix = onlyMatrix(report,
            "ordinary array{" + columnSpec + "} must still serialize as one MATRIX");
        require(Integer.valueOf(1).equals(matrix.matrixHorizontalAlignment()),
            "ordinary array{" + columnSpec + "} must retain the previous center alignment");
        assertContents(report, "ordinary array{" + columnSpec + "}", 'a', 'b', 'c', 'd');
    }

    private static MtefRecordNormalizer.NormalizationReport render(
            String latex, Consumer<LaTeXNode> beforeWrite) {
        LaTeXNode ast = new LaTeXParser().parseLaTeX(latex);
        beforeWrite.accept(ast);
        String astBefore = fingerprint(ast);
        byte[] mtef = new MtefWriter().write(ast);
        require(astBefore.equals(fingerprint(ast)),
            "MTEF writing must not mutate source AST content, ordering, or metadata");
        MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(mtef);
        require(!report.records().isEmpty(), "writer must emit parseable MTEF for: " + latex);
        return report;
    }

    private static String fingerprint(LaTeXNode node) {
        StringBuilder signature = new StringBuilder();
        signature.append(node.getType()).append('(').append(Objects.toString(node.getValue(), ""));
        new TreeMap<>(node.getMetadata()).forEach((key, value) ->
            signature.append('|').append(key).append('=').append(value));
        signature.append('[');
        for (LaTeXNode child : node.getChildren()) {
            signature.append(fingerprint(child)).append(';');
        }
        return signature.append(" ])").toString();
    }

    private static void setColumnSpec(LaTeXNode node, String environment, String columnSpec) {
        if (node.getType() == LaTeXNode.Type.ARRAY
                && environment.equals(node.getMetadata("environment"))) {
            node.setMetadata("columnSpec", columnSpec);
            node.setMetadata("columnCount", String.valueOf(columnSpec.length()));
        }
        for (LaTeXNode child : node.getChildren()) {
            setColumnSpec(child, environment, columnSpec);
        }
    }

    private static void setColumnCount(LaTeXNode node, String environment, String columnCount) {
        if (node.getType() == LaTeXNode.Type.ARRAY
                && environment.equals(node.getMetadata("environment"))) {
            node.setMetadata("columnCount", columnCount);
        }
        for (LaTeXNode child : node.getChildren()) {
            setColumnCount(child, environment, columnCount);
        }
    }

    private static boolean hasLeadingEmptyCell(LaTeXNode node, String environment) {
        if (node.getType() == LaTeXNode.Type.ARRAY
                && environment.equals(node.getMetadata("environment"))) {
            return node.getChildren().stream().anyMatch(row -> !row.getChildren().isEmpty()
                && row.getChildren().get(0).getChildren().isEmpty());
        }
        return node.getChildren().stream().anyMatch(child -> hasLeadingEmptyCell(child, environment));
    }

    private static MtefRecordNormalizer.CanonicalRecord onlyMatrix(
            MtefRecordNormalizer.NormalizationReport report, String message) {
        List<MtefRecordNormalizer.CanonicalRecord> matrices = new ArrayList<>();
        for (MtefRecordNormalizer.CanonicalRecord record : report.records()) {
            if (record.tag() == MtefRecord.MATRIX) {
                matrices.add(record);
            }
        }
        require(matrices.size() == 1, message + "; got " + matrices.size()
            + "; records=" + report.recordCounts() + "; signature=" + report.canonicalSignature());
        return matrices.get(0);
    }

    private static boolean hasTemplate(MtefRecordNormalizer.NormalizationReport report, int selector) {
        return report.records().stream().anyMatch(record -> record.tag() == MtefRecord.TMPL
            && Integer.valueOf(selector).equals(record.selector()));
    }

    private static void assertBraceAndContents(
            MtefRecordNormalizer.NormalizationReport report, String label) {
        require(hasTemplate(report, MtefRecord.TM_BRACE), label + " must preserve its left brace");
        assertEquationContents(report, label);
    }

    private static void assertEquationContents(
            MtefRecordNormalizer.NormalizationReport report, String label) {
        assertContents(report, label, 'x', '=', '1', 'y', '2');
    }

    private static void assertContents(MtefRecordNormalizer.NormalizationReport report,
                                       String label, char... expectedCharacters) {
        for (char expected : expectedCharacters) {
            boolean found = report.records().stream().anyMatch(record -> record.tag() == MtefRecord.CHAR
                && (Integer.valueOf((int) expected).equals(record.value())
                    || Integer.valueOf((int) expected).equals(record.mtcode())));
            require(found, label + " must preserve equation character '" + expected + "'");
        }
    }

    private static void assertCharacterOrder(MtefRecordNormalizer.NormalizationReport report,
                                             String label, char... expectedCharacters) {
        List<Integer> actual = new ArrayList<>();
        for (MtefRecordNormalizer.CanonicalRecord record : report.records()) {
            if (record.tag() != MtefRecord.CHAR) {
                continue;
            }
            Integer code = record.value() != null ? record.value() : record.mtcode();
            if (code != null) {
                actual.add(code);
            }
        }
        int nextExpected = 0;
        for (int code : actual) {
            if (code == expectedCharacters[nextExpected]) {
                nextExpected++;
                if (nextExpected == expectedCharacters.length) {
                    return;
                }
            }
        }
        throw new AssertionError(label + " must preserve character order "
            + new String(expectedCharacters) + "; got " + actual);
    }

    private static void assertCompactSourceFeatures(String latex, String label) {
        LaTeXNode ast = new LaTeXParser().parseLaTeX(latex);
        require(containsNodeValue(ast, "\\displaystyle"), label + " fixture must include a style declaration");
        require(containsNodeValue(ast, "\\mathrm"), label + " fixture must include scoped upright text");
        require(containsNodeValue(ast, "\\,"), label + " fixture must include an explicit spacing command");
        require(containsNodeValue(ast, "\\sqrt"), label + " fixture must include a root");
        require(containsNodeValue(ast, "\\frac"), label + " fixture must include fractions");
        require(containsNodeValue(ast, "_"), label + " fixture must include a subscript");
        require(containsNodeValue(ast, "^"), label + " fixture must include a superscript");
    }

    private static boolean containsNodeValue(LaTeXNode node, String value) {
        if (value.equals(node.getValue())) {
            return true;
        }
        return node.getChildren().stream().anyMatch(child -> containsNodeValue(child, value));
    }

    private static void require(boolean condition, String message) {
        assertionCount++;
        if (!condition) {
            throw new AssertionError(message);
        }
    }
}
