"""Read one view of a document: OCR text, word positions, ALTO and IIIF image."""

from gallica import Gallica

with Gallica() as gallica:
    document = gallica.document("ark:/12148/bpt6k5738219s")
    page = document.page(10)

    print(page.text()[:200])

    hits = document.search_text("Etretat", page=10)
    for item in hits:
        for match in item.matches:
            print("Etretat at", match.hpos, match.vpos, match.width, match.height)

    alto = page.alto()
    print(len(alto.words), "words, OCR of", alto.processing_date)
    for word in alto.words[:3]:
        print(word.text, word.confidence, word.box)

    info = page.iiif_info()
    print("full size:", info.width, "x", info.height)
    image = page.image(width=200)
    print(len(image), "bytes of JPEG")
