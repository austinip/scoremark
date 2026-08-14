from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


def make_score_pdf(path, pages=2):
    pdf = canvas.Canvas(str(path), pagesize=letter)
    width, height = letter
    for page_number in range(1, pages + 1):
        pdf.setTitle("QA Music Score")
        pdf.setFont("Times-Bold", 15)
        pdf.drawCentredString(width / 2, height - 42, "Etude in C")
        pdf.setFont("Times-Roman", 9)
        pdf.drawCentredString(width / 2, height - 57, "for testing notation-safe watermarking")
        for system in range(7):
            base = height - 110 - system * 88
            for line in range(5):
                y = base - line * 7
                pdf.setLineWidth(0.65)
                pdf.line(48, y, width - 48, y)
            for note in range(14):
                x = 72 + note * 32
                y = base - ((note + system) % 5) * 7
                pdf.setFillColorRGB(0, 0, 0)
                pdf.ellipse(x - 3.8, y - 2.6, x + 3.8, y + 2.6, fill=1, stroke=0)
                pdf.setLineWidth(1)
                pdf.line(x + 3.5, y, x + 3.5, y + 24)
            pdf.setFont("Times-Italic", 7)
            pdf.drawString(52, base + 13, "dolce" if system % 2 == 0 else "legato")
        pdf.setFont("Times-Roman", 8)
        pdf.drawCentredString(width / 2, 20, str(page_number))
        pdf.showPage()
    pdf.save()
