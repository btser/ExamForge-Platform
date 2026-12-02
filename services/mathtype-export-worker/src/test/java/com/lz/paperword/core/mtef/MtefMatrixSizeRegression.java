package com.lz.paperword.core.mtef;

import com.lz.paperword.core.latex.LaTeXNode;
import com.lz.paperword.core.latex.LaTeXParser;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.TreeMap;

/**
 * Dependency-free regression checks for the inherited MathType size at each
 * MATRIX cell boundary. This inspects serialized MTEF only; it does not call
 * Word or the native MathType renderer.
 */
public final class MtefMatrixSizeRegression {
    private static int assertionCount;

    private MtefMatrixSizeRegression() {}

    public static void main(String[] args) {
        List<String> failures = new ArrayList<>();
        runCase("source-021 system", MtefMatrixSizeRegression::source021SystemRowsStartAtMatrixEntrySize, failures);
        runCase("2x2 scripted cells", MtefMatrixSizeRegression::eachCellInScriptEndingMatrixStartsAtEntrySize, failures);
        runCase("nested SUB/SUB2 matrices", MtefMatrixSizeRegression::nestedMatrixPreservesSubAndSub2EntrySizes, failures);
        runCase("nested MATRIX cells", MtefMatrixSizeRegression::nestedMatrixHasIndependentCellSnapshot, failures);
        runCase("explicit matrix and cell sizes", MtefMatrixSizeRegression::matrixEntryAndCellOverridesRestoreExplicitSizes, failures);
        runCase("nested explicit style", MtefMatrixSizeRegression::nestedExplicitStyleRestoresOuterPayload, failures);
        runCase("fraction/root cells", MtefMatrixSizeRegression::fractionsAndRootsDoNotLeakTheirFinalScriptSize, failures);
        runCase("following sibling", MtefMatrixSizeRegression::followingSiblingUsesItsParentLineSize, failures);
        runCase("explicit-group in-scope sibling", MtefMatrixSizeRegression::explicitGroupSiblingKeepsExplicitSize, failures);
        runCase("explicit-group outer sibling", MtefMatrixSizeRegression::explicitGroupRestoresOuterSize, failures);
        runCase("writer reuse", MtefMatrixSizeRegression::reusedWriterMatchesFreshWriter, failures);
        runCase("LaTeX large matrix cells", MtefMatrixSizeRegression::largeMatrixCellsKeepExplicitSize, failures);
        runCase("LaTeX large in-scope sibling", MtefMatrixSizeRegression::largeInScopeSiblingKeepsExplicitSize, failures);
        runCase("LaTeX large outer sibling", MtefMatrixSizeRegression::largeOuterSiblingRestoresFull, failures);
        runCase("AST immutability", MtefMatrixSizeRegression::writerDoesNotMutateSourceAst, failures);
        if (!failures.isEmpty()) {
            throw new AssertionError("MtefMatrixSizeRegression failures:\n - " + String.join("\n - ", failures));
        }
        System.out.println("MtefMatrixSizeRegression: PASS (" + assertionCount + " assertions)");
    }

    private static void runCase(String label, Runnable test, List<String> failures) {
        try {
            test.run();
        } catch (AssertionError error) {
            failures.add(label + ": " + error.getMessage());
        }
    }

    private static void source021SystemRowsStartAtMatrixEntrySize() {
        String latex = "\\left\\{\\begin{aligned}"
            + "p_A=p_0\\\\p_B=p_0+h_B\\\\p_C=p_0-h_C"
            + "\\end{aligned}\\right.";
        Rendered rendered = render(latex);
        Matrix matrix = onlyMatrix(rendered.report(), "021 equation system should use one MATRIX");
        require(matrix.rows() == 3 && matrix.columns() == 1,
            "021 system fixture must be a 3-row, 1-column MATRIX; was "
                + matrix.rows() + "x" + matrix.columns());
        assertCellFirstGlyphSizes(rendered.report(), matrix, standard(MtefRecord.FULL),
            List.of('p', 'p', 'p'), "021 system rows");
    }

    private static void eachCellInScriptEndingMatrixStartsAtEntrySize() {
        Rendered rendered = render("\\begin{matrix}a_1&b_2\\\\c_3&d_4\\end{matrix}");
        Matrix matrix = onlyMatrix(rendered.report(), "ordinary two-column matrix should be present");
        require(matrix.rows() == 2 && matrix.columns() == 2,
            "ordinary matrix fixture must be 2x2");
        assertCellFirstGlyphSizes(rendered.report(), matrix, standard(MtefRecord.FULL),
            List.of('a', 'b', 'c', 'd'), "script-ending cells");
    }

    private static void nestedMatrixPreservesSubAndSub2EntrySizes() {
        Rendered sub = render("x_{\\begin{matrix}a_1\\\\b_2\\end{matrix}}");
        Matrix subMatrix = onlyMatrix(sub.report(), "matrix in a subscript should be present");
        assertCellFirstGlyphSizes(sub.report(), subMatrix, standard(MtefRecord.SUB),
            List.of('a', 'b'), "matrix in SUB");

        Rendered sub2 = render("x_{\\scriptscriptstyle \\begin{matrix}c_3\\\\d_4\\end{matrix}}");
        Matrix sub2Matrix = onlyMatrix(sub2.report(), "matrix in a second-level subscript should be present");
        assertCellFirstGlyphSizes(sub2.report(), sub2Matrix, standard(MtefRecord.SUB2),
            List.of('c', 'd'), "matrix in SUB2");
    }

    private static void nestedMatrixHasIndependentCellSnapshot() {
        String latex = "\\begin{matrix}"
            + "\\begin{matrix}a_1\\\\b_2\\end{matrix}&c_3\\\\"
            + "d_4&e_5\\end{matrix}";
        Rendered rendered = render(latex);
        Matrix outer = matrixWithShape(rendered.report(), 2, 2,
            "outer matrix with nested matrix in its first cell");
        Matrix inner = matrixWithShape(rendered.report(), 2, 1,
            "inner matrix in the outer first cell");
        assertCellFirstGlyphSizes(rendered.report(), inner, standard(MtefRecord.FULL),
            List.of('a', 'b'), "nested inner matrix rows");
        assertCellFirstGlyphSizes(rendered.report(), outer, standard(MtefRecord.FULL),
            List.of('a', 'c', 'd', 'e'), "outer matrix cells after nested matrix");
    }

    private static void matrixEntryAndCellOverridesRestoreExplicitSizes() {
        String enclosingLarge = "\\style{font-size:18pt}{"
            + "\\begin{matrix}a_1\\\\b_2\\end{matrix}}";
        Rendered large = render(enclosingLarge);
        Matrix largeMatrix = onlyMatrix(large.report(), "explicit-size matrix should be present");
        SizeState largeEntry = explicit(18 * 32, "18pt matrix entry");
        assertCellFirstGlyphSizes(large.report(), largeMatrix, largeEntry,
            List.of('a', 'b'), "matrix inside explicit 18pt style");
        require(countRawSequence(large.bytes(), explicitSizeBytes(18 * 32)) >= 2,
            "18pt SIZE record must include its full payload when restored for a later cell");

        String localOverride = "\\begin{matrix}"
            + "\\style{font-size:18pt}{a_1}&b_2\\\\c_3&d_4"
            + "\\end{matrix}";
        Rendered overridden = render(localOverride);
        Matrix overriddenMatrix = onlyMatrix(overridden.report(), "local-size matrix should be present");
        List<Cell> cells = cells(overridden.report(), overriddenMatrix);
        require(cells.size() == 4, "local-size matrix must have four cells");
        assertGlyphState(overridden.report(), cells.get(0), 'a', explicit(18 * 32, "cell override"),
            "explicit size inside first cell");
        for (int index = 1; index < cells.size(); index++) {
            assertGlyphState(overridden.report(), cells.get(index),
                List.of('b', 'c', 'd').get(index - 1), standard(MtefRecord.FULL),
                "cell after local explicit-size override #" + index);
        }
    }

    private static void fractionsAndRootsDoNotLeakTheirFinalScriptSize() {
        String latex = "\\begin{matrix}"
            + "p_A+\\frac{x_1}{y_2}&q_B+\\sqrt{r_3}\\\\"
            + "u_C+\\sqrt{v_4}&w_D+\\frac{m_5}{n_6}"
            + "\\end{matrix}";
        Rendered rendered = render(latex);
        Matrix matrix = onlyMatrix(rendered.report(), "fraction/root matrix should be present");
        assertCellFirstGlyphSizes(rendered.report(), matrix, standard(MtefRecord.FULL),
            List.of('p', 'q', 'u', 'w'), "fraction/root endpoints");
    }

    private static void followingSiblingUsesItsParentLineSize() {
        Rendered rendered = render("\\begin{matrix}p_0\\\\q_1\\end{matrix}+Z");
        Matrix matrix = onlyMatrix(rendered.report(), "matrix with a following sibling should be present");
        assertCellFirstGlyphSizes(rendered.report(), matrix, standard(MtefRecord.FULL),
            List.of('p', 'q'), "matrix before sibling");
        int firstMatchingZ = findGlyphOutsideMatrix(rendered.report(), matrix, 'Z');
        require(firstMatchingZ >= 0, "following Z glyph must be present after the matrix");
        assertCharState(rendered.report(), firstMatchingZ, standard(MtefRecord.FULL),
            "following sibling must keep the parent LINE size");
    }

    private static void nestedExplicitStyleRestoresOuterPayload() {
        String latex = "\\style{font-size:18pt}{a"
            + "\\style{font-size:24pt}{b}c}";
        Rendered rendered = render(latex);
        int cIndex = findChar(rendered.report(), 'c', 0);
        require(cIndex >= 0, "outer explicit-style trailing c must be present");
        assertCharState(rendered.report(), cIndex, explicit(18 * 32, "outer 18pt style"),
            "nested style must restore the exact outer 18pt payload");
        require(countRawSequence(rendered.bytes(), explicitSizeBytes(24 * 32)) >= 1,
            "inner 24pt style must carry a complete explicit-size payload");
        require(countRawSequence(rendered.bytes(), explicitSizeBytes(18 * 32)) >= 2,
            "outer 18pt style must be restored with its exact payload after nested 24pt style");
    }

    private static Rendered explicitGroupRender() {
        String grouped = "\\style{font-size:18pt}{"
            + "\\begin{matrix}a_1\\\\b_2\\end{matrix}+Z} + Q";
        return render(grouped);
    }

    private static void explicitGroupSiblingKeepsExplicitSize() {
        Rendered rendered = explicitGroupRender();
        int zIndex = findChar(rendered.report(), 'Z', 0);
        require(zIndex >= 0, "explicit-group Z must be present");
        assertCharState(rendered.report(), zIndex, explicit(18 * 32, "group 18pt size"),
            "sibling after MATRIX inside explicit-size group");
    }

    private static void explicitGroupRestoresOuterSize() {
        Rendered rendered = explicitGroupRender();
        int zIndex = findChar(rendered.report(), 'Z', 0);
        int qIndex = findChar(rendered.report(), 'Q', 0);
        require(zIndex >= 0 && qIndex > zIndex,
            "explicit-group Z and post-group Q must appear in order");
        assertCharState(rendered.report(), qIndex, standard(MtefRecord.FULL),
            "sibling after explicit-size group must return to outer FULL");
    }

    private static void reusedWriterMatchesFreshWriter() {
        MtefWriter reused = new MtefWriter();
        reused.write(new LaTeXParser().parseLaTeX(
            "\\style{font-size:18pt}{\\begin{matrix}a_1\\\\b_2\\end{matrix}}"));
        byte[] afterExplicitMatrix = reused.write(new LaTeXParser().parseLaTeX(
            "\\begin{matrix}c_3\\\\d_4\\end{matrix}"));
        byte[] freshWriter = new MtefWriter().write(new LaTeXParser().parseLaTeX(
            "\\begin{matrix}c_3\\\\d_4\\end{matrix}"));
        require(java.util.Arrays.equals(afterExplicitMatrix, freshWriter),
            "reusing a writer after an explicit-size matrix must match a fresh writer");
    }

    private static Rendered largeDeclarationRender() {
        String latex = "{\\large \\begin{matrix}a_1\\\\b_2\\end{matrix}+Z}+Q";
        return render(latex);
    }

    private static void largeMatrixCellsKeepExplicitSize() {
        Rendered rendered = largeDeclarationRender();
        Matrix matrix = onlyMatrix(rendered.report(), "LaTeX large group matrix should be present");
        SizeState large = explicit(461, "LaTeX \\large (14.4pt)");
        assertCellFirstGlyphSizes(rendered.report(), matrix, large,
            List.of('a', 'b'), "matrix under LaTeX \\large");
        require(countRawSequence(rendered.bytes(), explicitSizeBytes(461)) >= 2,
            "LaTeX \\large SIZE must include the full 16-bit payload when restored between cells");
    }

    private static void largeInScopeSiblingKeepsExplicitSize() {
        Rendered rendered = largeDeclarationRender();
        int zIndex = findChar(rendered.report(), 'Z', 0);
        require(zIndex >= 0, "LaTeX \\large inner Z must be present");
        assertCharState(rendered.report(), zIndex, explicit(461, "LaTeX \\large (14.4pt)"),
            "following expression inside LaTeX \\large group");
    }

    private static void largeOuterSiblingRestoresFull() {
        Rendered rendered = largeDeclarationRender();
        int zIndex = findChar(rendered.report(), 'Z', 0);
        int qIndex = findChar(rendered.report(), 'Q', 0);
        require(zIndex >= 0 && qIndex > zIndex,
            "LaTeX \\large inner Z and outer Q must appear in order");
        assertCharState(rendered.report(), qIndex, standard(MtefRecord.FULL),
            "expression after LaTeX \\large group");
    }

    private static void writerDoesNotMutateSourceAst() {
        String latex = "\\style{font-size:18pt}{\\begin{matrix}a_1\\\\b_2\\end{matrix}}";
        LaTeXNode ast = new LaTeXParser().parseLaTeX(latex);
        String before = fingerprint(ast);
        new MtefWriter().write(ast);
        require(before.equals(fingerprint(ast)),
            "matrix size snapshot/restore must not mutate source AST metadata or child order");
    }

    private static Rendered render(String latex) {
        LaTeXNode ast = new LaTeXParser().parseLaTeX(latex);
        String before = fingerprint(ast);
        byte[] bytes = new MtefWriter().write(ast);
        require(before.equals(fingerprint(ast)),
            "MTEF writing must not mutate source AST: " + latex);
        MtefRecordNormalizer.NormalizationReport report = MtefRecordNormalizer.normalize(bytes);
        require(!report.records().isEmpty(), "writer must emit parseable MTEF for: " + latex);
        return new Rendered(bytes, report);
    }

    private static Matrix onlyMatrix(MtefRecordNormalizer.NormalizationReport report, String message) {
        List<Matrix> matrices = matrices(report);
        require(matrices.size() == 1, message + "; found " + matrices.size()
            + " matrices in " + report.recordCounts());
        return matrices.get(0);
    }

    private static Matrix matrixWithShape(MtefRecordNormalizer.NormalizationReport report,
                                          int rows, int columns, String label) {
        List<Matrix> matches = matrices(report).stream()
            .filter(matrix -> matrix.rows() == rows && matrix.columns() == columns).toList();
        require(matches.size() == 1, label + " should have one " + rows + "x" + columns
            + " MATRIX; found " + matches.size());
        return matches.get(0);
    }

    private static List<Matrix> matrices(MtefRecordNormalizer.NormalizationReport report) {
        List<Matrix> result = new ArrayList<>();
        List<MtefRecordNormalizer.CanonicalRecord> records = report.records();
        for (int index = 0; index < records.size(); index++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(index);
            if (record.tag() == MtefRecord.MATRIX) {
                require(record.rows() != null && record.columns() != null,
                    "MATRIX header must include row and column counts");
                result.add(new Matrix(index, record.rows(), record.columns()));
            }
        }
        return result;
    }

    private static List<Cell> cells(MtefRecordNormalizer.NormalizationReport report, Matrix matrix) {
        List<MtefRecordNormalizer.CanonicalRecord> records = report.records();
        List<Cell> result = new ArrayList<>();
        int cursor = matrix.index() + 1;
        for (int cellIndex = 0; cellIndex < matrix.rows() * matrix.columns(); cellIndex++) {
            // The writer may restore the matrix-entry SIZE immediately before
            // opening the next cell LINE. Those differential state records are
            // outside the LINE but still belong to this cell boundary.
            while (cursor < records.size() && isSizeRecord(records.get(cursor).tag())) {
                cursor++;
            }
            require(cursor < records.size() && records.get(cursor).tag() == MtefRecord.LINE,
                "MATRIX cell " + cellIndex + " must start with a LINE; record index=" + cursor
                    + "; nearby=" + records.subList(Math.max(matrix.index(), cursor - 3),
                        Math.min(records.size(), cursor + 5)));
            MtefRecordNormalizer.CanonicalRecord line = records.get(cursor);
            require(!Boolean.TRUE.equals(line.nullLine()),
                "expected a content LINE for MATRIX cell " + cellIndex);
            int end = matchingEnd(records, cursor);
            require(end > cursor, "MATRIX cell LINE must have a matching END at cell " + cellIndex);
            result.add(new Cell(cursor, end));
            cursor = end + 1;
        }
        return List.copyOf(result);
    }

    private static int matchingEnd(List<MtefRecordNormalizer.CanonicalRecord> records, int start) {
        int depth = 0;
        for (int index = start; index < records.size(); index++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(index);
            int tag = record.tag();
            if ((tag == MtefRecord.LINE && !Boolean.TRUE.equals(record.nullLine()))
                    || tag == MtefRecord.TMPL || tag == MtefRecord.PILE
                    || tag == MtefRecord.MATRIX || tag == MtefRecord.EMBELL) {
                depth++;
            } else if (tag == MtefRecord.END && --depth == 0) {
                return index;
            }
        }
        return -1;
    }

    private static boolean isSizeRecord(int tag) {
        return tag == MtefRecord.SIZE || (tag >= MtefRecord.FULL && tag <= MtefRecord.SUBSYM);
    }

    private static void assertCellFirstGlyphSizes(
            MtefRecordNormalizer.NormalizationReport report,
            Matrix matrix,
            SizeState expected,
            List<Character> glyphs,
            String label) {
        List<Cell> cells = cells(report, matrix);
        require(cells.size() == glyphs.size(), label + " expected " + glyphs.size()
            + " cells but got " + cells.size());
        for (int index = 0; index < cells.size(); index++) {
            assertGlyphState(report, cells.get(index), glyphs.get(index), expected,
                label + " cell " + index);
        }
    }

    private static void assertGlyphState(
            MtefRecordNormalizer.NormalizationReport report,
            Cell cell,
            char expectedGlyph,
            SizeState expectedState,
            String label) {
        List<MtefRecordNormalizer.CanonicalRecord> records = report.records();
        int glyphIndex = -1;
        for (int index = cell.start() + 1; index < cell.end(); index++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(index);
            if (record.tag() == MtefRecord.CHAR
                    && Integer.valueOf((int) expectedGlyph).equals(record.mtcode())) {
                glyphIndex = index;
                break;
            }
        }
        require(glyphIndex >= 0, label + " must contain its first glyph '" + expectedGlyph + "'");
        SizeState actual = sizeBefore(records, glyphIndex);
        require(expectedState.equals(actual), label + " glyph '" + expectedGlyph
            + "' must start at " + expectedState + " but starts at " + actual
            + "; nearby records=" + records.subList(Math.max(cell.start(), glyphIndex - 3),
                Math.min(cell.end() + 1, glyphIndex + 4)));
    }

    private static int findGlyphOutsideMatrix(
            MtefRecordNormalizer.NormalizationReport report, Matrix matrix, char glyph) {
        List<MtefRecordNormalizer.CanonicalRecord> records = report.records();
        int matrixEnd = matchingEnd(records, matrix.index());
        for (int index = matrixEnd + 1; index < records.size(); index++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(index);
            if (record.tag() == MtefRecord.CHAR
                    && Integer.valueOf((int) glyph).equals(record.mtcode())) {
                return index;
            }
        }
        return -1;
    }

    private static int findChar(MtefRecordNormalizer.NormalizationReport report, char glyph, int from) {
        List<MtefRecordNormalizer.CanonicalRecord> records = report.records();
        for (int index = Math.max(from, 0); index < records.size(); index++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(index);
            if (record.tag() == MtefRecord.CHAR
                    && Integer.valueOf((int) glyph).equals(record.mtcode())) return index;
        }
        return -1;
    }

    private static void assertCharState(
            MtefRecordNormalizer.NormalizationReport report,
            int glyphIndex,
            SizeState expected,
            String label) {
        SizeState actual = sizeBefore(report.records(), glyphIndex);
        require(expected.equals(actual), label + " must start at " + expected + " but starts at " + actual
            + "; nearby=" + report.records().subList(Math.max(0, glyphIndex - 5),
                Math.min(report.records().size(), glyphIndex + 3)));
    }

    private static SizeState sizeBefore(List<MtefRecordNormalizer.CanonicalRecord> records, int index) {
        SizeState size = standard(MtefRecord.FULL);
        for (int cursor = 0; cursor < index; cursor++) {
            MtefRecordNormalizer.CanonicalRecord record = records.get(cursor);
            if (record.tag() >= MtefRecord.FULL && record.tag() <= MtefRecord.SUBSYM) {
                size = standard(record.tag());
            } else if (record.tag() == MtefRecord.SIZE) {
                require(record.value() != null,
                    "SIZE record must contain its normalized payload value at record " + cursor);
                size = explicit(record.value(), "SIZE record at index " + cursor);
            }
        }
        return size;
    }

    private static SizeState standard(int tag) {
        return new SizeState(tag, null);
    }

    private static SizeState explicit(int units, String label) {
        require(units > 0, label + " must contain a positive explicit size");
        return new SizeState(MtefRecord.SIZE, units);
    }

    private static int[] explicitSizeBytes(int units) {
        return new int[] { MtefRecord.SIZE, 101, units & 0xff, (units >>> 8) & 0xff };
    }

    private static int countRawSequence(byte[] bytes, int[] sequence) {
        int count = 0;
        for (int start = 0; start <= bytes.length - sequence.length; start++) {
            boolean matches = true;
            for (int offset = 0; offset < sequence.length; offset++) {
                if ((bytes[start + offset] & 0xff) != sequence[offset]) {
                    matches = false;
                    break;
                }
            }
            if (matches) count++;
        }
        return count;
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
        return signature.append("])" ).toString();
    }

    private static void require(boolean condition, String message) {
        assertionCount++;
        if (!condition) throw new AssertionError(message);
    }

    private record Rendered(byte[] bytes, MtefRecordNormalizer.NormalizationReport report) {}
    private record Matrix(int index, int rows, int columns) {}
    private record Cell(int start, int end) {}
    private record SizeState(int tag, Integer explicitUnits) {}
}
