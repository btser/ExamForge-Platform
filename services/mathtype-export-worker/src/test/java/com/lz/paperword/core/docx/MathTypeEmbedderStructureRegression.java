package com.lz.paperword.core.docx;

import org.apache.poi.openxml4j.opc.OPCPackage;
import org.apache.poi.openxml4j.opc.PackagePart;
import org.apache.poi.openxml4j.opc.PackagePartName;
import org.apache.poi.openxml4j.opc.PackageRelationship;
import org.apache.poi.openxml4j.opc.PackagingURIHelper;
import org.apache.poi.openxml4j.opc.TargetMode;
import org.apache.poi.xwpf.usermodel.XWPFDocument;
import org.apache.poi.xwpf.usermodel.XWPFParagraph;
import org.apache.poi.xwpf.usermodel.XWPFRun;
import org.w3c.dom.Document;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;

import javax.xml.XMLConstants;
import javax.xml.namespace.NamespaceContext;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.xpath.XPath;
import javax.xml.xpath.XPathConstants;
import javax.xml.xpath.XPathFactory;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.lang.reflect.Method;
import java.util.Iterator;
import java.util.Locale;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * Dependency-free regression harness for MathTypeEmbedder's run replacement.
 * Compile and run against the shaded worker JAR; no native MathType call or
 * formula preview is needed because this invokes only the XML insertion step.
 */
public final class MathTypeEmbedderStructureRegression {
    private static final String W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
    private static final String R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
    private static final String V = "urn:schemas-microsoft-com:vml";
    private static final String O = "urn:schemas-microsoft-com:office:office";

    private MathTypeEmbedderStructureRegression() {}

    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.US);
        byte[] docx = createDocumentWithMathTypeObject();
        Map<String, byte[]> entries = readZipEntries(docx);
        Document document = parseXml(entries.get("word/document.xml"));
        Document relationships = parseXml(entries.get("word/_rels/document.xml.rels"));
        XPath xpath = newXPath();

        NodeList directRuns = (NodeList) xpath.evaluate(
            "/w:document/w:body/w:p/w:r", document, XPathConstants.NODESET);
        require(directRuns.getLength() == 2,
            "target replacement must preserve target and suffix as direct sibling runs");
        require("linked prefix".equals(xpath.evaluate(
                "string(/w:document/w:body/w:p/w:hyperlink/w:r/w:t)", document)),
            "preceding hyperlink run must remain intact");

        NodeList mathObjects = (NodeList) xpath.evaluate(
            "/w:document/w:body/w:p/w:r[1]/w:object", document, XPathConstants.NODESET);
        require(mathObjects.getLength() == 1,
            "MathType object must be a direct child of the target run");
        NodeList nestedRuns = (NodeList) xpath.evaluate(
            "/w:document/w:body/w:p/w:r[1]//w:r", document, XPathConstants.NODESET);
        require(nestedRuns.getLength() == 0,
            "replacement run must not contain another w:r");

        String oleId = xpath.evaluate("string(/w:document/w:body/w:p/w:r[1]/w:object/o:OLEObject/@r:id)", document);
        String imageId = xpath.evaluate("string(/w:document/w:body/w:p/w:r[1]/w:object/v:shape/v:imagedata/@r:id)", document);
        require(!oleId.isEmpty() && relationshipExists(relationships, oleId),
            "OLE object must reference a relationship present in document.xml.rels");
        require(!imageId.isEmpty() && relationshipExists(relationships, imageId),
            "preview image must reference a relationship present in document.xml.rels");

        String width = xpath.evaluate("string(/w:document/w:body/w:p/w:r[1]/w:object/@w:dxaOrig)", document);
        String height = xpath.evaluate("string(/w:document/w:body/w:p/w:r[1]/w:object/@w:dyaOrig)", document);
        require("2468".equals(width), "object width must be retained in twentieths of a point");
        require("810".equals(height), "object height must be retained in twentieths of a point");
        require("width:123.400pt;height:40.550pt".equals(
                xpath.evaluate("string(/w:document/w:body/w:p/w:r[1]/w:object/v:shape/@style)", document)),
            "preview shape dimensions must be retained");

        String position = xpath.evaluate(
            "string(/w:document/w:body/w:p/w:r[1]/w:rPr/w:position/@w:val)", document);
        require("-7".equals(position), "run baseline position must be retained in w:rPr");
        System.out.println("PASS: MathType object is a direct run child with intact relationships, dimensions, and rPr position");
    }

    private static byte[] createDocumentWithMathTypeObject() throws Exception {
        try (XWPFDocument document = new XWPFDocument()) {
            XWPFParagraph paragraph = document.createParagraph();
            XWPFRun prefix = paragraph.createHyperlinkRun("https://example.test/");
            prefix.setText("linked prefix");
            XWPFRun target = paragraph.createRun();
            target.setText("placeholder");
            XWPFRun suffix = paragraph.createRun();
            suffix.setText("after");

            OPCPackage pkg = document.getPackage();
            PackagePartName oleName = PackagingURIHelper.createPartName("/word/embeddings/test-ole.bin");
            PackagePart olePart = pkg.createPart(oleName,
                "application/vnd.openxmlformats-officedocument.oleObject");
            PackagePartName imageName = PackagingURIHelper.createPartName("/word/media/test-preview.png");
            PackagePart imagePart = pkg.createPart(imageName, "image/png");
            PackagePart documentPart = document.getPackagePart();
            PackageRelationship oleRelationship = documentPart.addRelationship(
                olePart.getPartName(), TargetMode.INTERNAL,
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject");
            PackageRelationship imageRelationship = documentPart.addRelationship(
                imagePart.getPartName(), TargetMode.INTERNAL,
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image");

            Method insert = MathTypeEmbedder.class.getDeclaredMethod(
                "insertOleObjectXml", XWPFParagraph.class, XWPFRun.class,
                String.class, String.class, int.class, int.class, int.class,
                double.class, double.class, String.class, double.class);
            insert.setAccessible(true);
            insert.invoke(new MathTypeEmbedder(), paragraph, target,
                oleRelationship.getId(), imageRelationship.getId(),
                1, 40, 20, 123.4d, 40.55d, "x^2", 3.25d);

            ByteArrayOutputStream output = new ByteArrayOutputStream();
            document.write(output);
            return output.toByteArray();
        }
    }

    private static Map<String, byte[]> readZipEntries(byte[] data) throws Exception {
        Map<String, byte[]> entries = new java.util.HashMap<>();
        try (ZipInputStream zip = new ZipInputStream(new ByteArrayInputStream(data))) {
            ZipEntry entry;
            while ((entry = zip.getNextEntry()) != null) {
                entries.put(entry.getName(), zip.readAllBytes());
            }
        }
        return entries;
    }

    private static Document parseXml(byte[] xml) throws Exception {
        DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
        factory.setNamespaceAware(true);
        factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        return factory.newDocumentBuilder().parse(new ByteArrayInputStream(xml));
    }

    private static XPath newXPath() {
        XPath xpath = XPathFactory.newInstance().newXPath();
        xpath.setNamespaceContext(new NamespaceContext() {
            private final Map<String, String> namespaces = Map.of(
                "w", W, "r", R, "v", V, "o", O);

            @Override
            public String getNamespaceURI(String prefix) {
                return namespaces.getOrDefault(prefix, XMLConstants.NULL_NS_URI);
            }

            @Override
            public String getPrefix(String namespaceURI) {
                return namespaces.entrySet().stream()
                    .filter(entry -> entry.getValue().equals(namespaceURI))
                    .map(Map.Entry::getKey).findFirst().orElse(null);
            }

            @Override
            public Iterator<String> getPrefixes(String namespaceURI) {
                String prefix = getPrefix(namespaceURI);
                return prefix == null ? java.util.Collections.emptyIterator()
                    : java.util.Collections.singleton(prefix).iterator();
            }
        });
        return xpath;
    }

    private static boolean relationshipExists(Document relationships, String id) {
        NodeList nodes = relationships.getElementsByTagNameNS(
            "http://schemas.openxmlformats.org/package/2006/relationships", "Relationship");
        for (int i = 0; i < nodes.getLength(); i++) {
            Node node = nodes.item(i);
            if (id.equals(node.getAttributes().getNamedItem("Id").getNodeValue())) {
                return true;
            }
        }
        return false;
    }

    private static void require(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
    }
}
