'use client';

import type { ConsultationResult, SpeakerSegment } from '../types';

interface ReportData {
  patientId: string;
  sessionId: string;
  date: string;
  segments: SpeakerSegment[];
  result: ConsultationResult | null;
}

type RGB = [number, number, number];
const fill = (doc: any, c: RGB) => doc.setFillColor(c[0], c[1], c[2]);
const textC = (doc: any, c: RGB) => doc.setTextColor(c[0], c[1], c[2]);

/**
 * Extract medication lines from the SOAP Plan section.
 * Looks for patterns like drug names, dosages, frequencies.
 */
function extractMedicationsFromPlan(plan: string): { drug: string; instruction: string }[] {
  if (!plan) return [];
  const lines = plan.split(/\n|(?:\d+\.\s)/).filter(l => l.trim());
  const meds: { drug: string; instruction: string }[] = [];
  const medKeywords = /prescri|medicat|mg|mcg|tablet|capsule|oral|inject|topical|qhs|bid|tid|qid|prn|daily|twice|thrice|once/i;
  for (const line of lines) {
    const trimmed = line.trim().replace(/^[-•*]\s*/, '');
    if (medKeywords.test(trimmed)) {
      const parts = trimmed.split(/[-–:]/, 2);
      meds.push({
        drug: parts[0]?.trim() || trimmed,
        instruction: parts[1]?.trim() || trimmed,
      });
    }
  }
  return meds;
}

export async function generateReport(data: ReportData): Promise<void> {
  const { jsPDF } = await import('jspdf');
  const doc = new jsPDF({ orientation: 'portrait', unit: 'mm', format: 'a4' });

  const W = 210;
  const M = 18;
  const CW = W - 2 * M;
  let y = 0;

  const INK: RGB = [19, 22, 20];
  const DARK: RGB = [19, 22, 20];
  const ACCENT: RGB = [155, 44, 31];
  const WHITE: RGB = [244, 243, 239];
  const GRAY: RGB = [92, 98, 94];

  const checkPage = (need: number) => { if (y + need > 280) { doc.addPage(); y = 20; } };

  // Get actual data from result or use placeholder text
  const soap = data.result?.soap || {
    subjective: 'No data available — consultation not finalized.',
    objective: 'No objective data recorded.',
    assessment: 'No assessment generated.',
    plan: 'No plan generated.',
  };
  const confidence = data.result?.confidence_score ?? 0;
  const billingCodes = data.result?.billing_codes || [];
  const intents = data.result?.intents || [];
  const safetyFlags = data.result?.safety_flags || [];

  // === HEADER ===
  fill(doc, DARK); doc.rect(0, 0, W, 44, 'F');
  fill(doc, INK); doc.rect(0, 44, W, 2, 'F');

  doc.setFont('helvetica', 'bold'); doc.setFontSize(22); textC(doc, WHITE);
  doc.text('CURA', M, 20);
  doc.setFont('helvetica', 'normal'); doc.setFontSize(9); textC(doc, WHITE);
  doc.text('Clinical Documentation System — Consultation Report', M, 28);
  doc.text(data.date, W - M, 20, { align: 'right' });
  doc.text(`Session: ${data.sessionId.slice(0, 24)}`, W - M, 28, { align: 'right' });

  doc.setFont('helvetica', 'bold'); doc.setFontSize(11); textC(doc, WHITE);
  doc.text('CLINICAL CONSULTATION REPORT', M, 38);
  y = 54;

  // === PATIENT INFO BOX ===
  doc.setFillColor(244, 243, 239); doc.rect(M, y, CW, 22, 'F');
  doc.setDrawColor(19, 22, 20); doc.rect(M, y, CW, 22, 'S');

  doc.setFont('helvetica', 'bold'); doc.setFontSize(8); doc.setTextColor(92, 98, 94);
  doc.text('PATIENT ID', M + 6, y + 8);
  doc.text('DATE', M + 55, y + 8);
  doc.text('AUDITOR SCORE', M + 106, y + 8);
  doc.text('SEGMENTS', M + 150, y + 8);

  doc.setFont('helvetica', 'bold'); doc.setFontSize(12); textC(doc, INK);
  doc.text(data.patientId, M + 6, y + 17);
  doc.setFont('helvetica', 'normal'); doc.setFontSize(10);
  doc.text(data.date, M + 55, y + 17);
  doc.setFont('helvetica', 'bold'); textC(doc, confidence >= 80 ? INK : ACCENT);
  doc.text(`${confidence}%`, M + 106, y + 17);
  textC(doc, INK);
  doc.text(`${data.segments.length}`, M + 150, y + 17);
  y += 30;

  // === SOAP NOTE (from agentic pipeline) ===
  const soapSections: { key: string; label: string; text: string; color: RGB }[] = [
    { key: 'S', label: 'SUBJECTIVE', text: soap.subjective, color: INK },
    { key: 'O', label: 'OBJECTIVE', text: soap.objective, color: INK },
    { key: 'A', label: 'ASSESSMENT', text: soap.assessment, color: INK },
    { key: 'P', label: 'PLAN', text: soap.plan, color: INK },
  ];

  doc.setFont('helvetica', 'bold'); doc.setFontSize(11); textC(doc, INK);
  doc.text('SOAP Note', M, y);
  fill(doc, INK); doc.rect(M, y + 2, 24, 0.8, 'F');
  y += 8;

  for (const s of soapSections) {
    checkPage(30);
    fill(doc, s.color); doc.rect(M, y, 7, 7, 'F');
    doc.setFont('helvetica', 'bold'); doc.setFontSize(9); textC(doc, WHITE);
    doc.text(s.key, M + 2.3, y + 5.2);
    doc.setFont('helvetica', 'bold'); doc.setFontSize(7); doc.setTextColor(92, 98, 94);
    doc.text(s.label, M + 10, y + 3);
    doc.setFont('helvetica', 'normal'); doc.setFontSize(9); doc.setTextColor(59, 64, 61);
    const lines = doc.splitTextToSize(s.text || 'N/A', CW - 12);
    doc.text(lines, M + 10, y + 8);
    y += 10 + lines.length * 4.2;
  }
  y += 4;

  // === DIAGNOSIS ===
  checkPage(35);
  doc.setFont('helvetica', 'bold'); doc.setFontSize(11); textC(doc, INK);
  doc.text('Diagnosis & Clinical Assessment', M, y);
  fill(doc, INK); doc.rect(M, y + 2, 48, 0.8, 'F');
  y += 10;

  doc.setFillColor(244, 243, 239); doc.rect(M, y, CW, 20, 'F');
  doc.setDrawColor(19, 22, 20); doc.rect(M, y, CW, 20, 'S');
  doc.setFont('helvetica', 'bold'); doc.setFontSize(8); textC(doc, INK);
  doc.text('PRIMARY ASSESSMENT (Clinician verification required)', M + 6, y + 7);
  doc.setFont('helvetica', 'normal'); doc.setFontSize(9); doc.setTextColor(59, 64, 61);
  const diagLines = doc.splitTextToSize(soap.assessment || 'No assessment', CW - 14);
  doc.text(diagLines, M + 6, y + 13);
  y += 24 + Math.max(0, (diagLines.length - 1) * 4);

  // === PRESCRIPTION ===
  const medications = extractMedicationsFromPlan(soap.plan);
  if (medications.length > 0 || intents.length > 0) {
    checkPage(40);
    doc.setFont('helvetica', 'bold'); doc.setFontSize(11); textC(doc, INK);
    doc.text('Prescription & Orders', M, y);
    fill(doc, INK); doc.rect(M, y + 2, 34, 0.8, 'F');
    y += 10;

    if (medications.length > 0) {
      doc.setFillColor(244, 243, 239); doc.rect(M, y, CW, 7, 'F');
      doc.setFont('helvetica', 'bold'); doc.setFontSize(7); doc.setTextColor(92, 98, 94);
      doc.text('MEDICATION', M + 4, y + 5);
      doc.text('INSTRUCTIONS', M + 70, y + 5);
      y += 9;

      for (const rx of medications) {
        checkPage(10);
        doc.setFont('helvetica', 'bold'); doc.setFontSize(9); textC(doc, INK);
        doc.text(rx.drug.slice(0, 40), M + 4, y + 4);
        doc.setFont('helvetica', 'normal'); doc.setTextColor(59, 64, 61);
        const instrLines = doc.splitTextToSize(rx.instruction, CW - 74);
        doc.text(instrLines, M + 70, y + 4);
        doc.setDrawColor(213, 210, 200); doc.line(M, y + 7, M + CW, y + 7);
        y += 8 + Math.max(0, (instrLines.length - 1) * 4);
      }
      y += 4;
    }

    if (intents.length > 0) {
      checkPage(15);
      doc.setFont('helvetica', 'bold'); doc.setFontSize(8); doc.setTextColor(92, 98, 94);
      doc.text('CLINICAL ORDERS', M + 4, y + 4);
      y += 7;
      for (const intent of intents) {
        checkPage(8);
        doc.setFont('helvetica', 'bold'); doc.setFontSize(8); textC(doc, INK);
        doc.text(`[${intent.type}]`, M + 4, y + 4);
        doc.setFont('helvetica', 'normal'); doc.setTextColor(59, 64, 61);
        doc.text(intent.item, M + 30, y + 4);
        y += 6;
      }
      y += 4;
    }
  }

  // === SAFETY ALERTS ===
  if (safetyFlags.length > 0) {
    checkPage(20);
    doc.setFont('helvetica', 'bold'); doc.setFontSize(11); textC(doc, ACCENT);
    doc.text('Safety Alerts (Requires review)', M, y);
    fill(doc, ACCENT); doc.rect(M, y + 2, 42, 0.8, 'F');
    y += 10;

    for (const flag of safetyFlags) {
      checkPage(10);
      doc.setFillColor(244, 243, 239); doc.rect(M, y, CW, 8, 'F');
      doc.setDrawColor(155, 44, 31); doc.rect(M, y, CW, 8, 'S');
      doc.setFont('helvetica', 'bold'); doc.setFontSize(7); textC(doc, ACCENT);
      doc.text(`[${flag.level}]`, M + 3, y + 5.5);
      doc.setFont('helvetica', 'normal'); doc.setFontSize(8); textC(doc, INK);
      doc.text(flag.message.slice(0, 100), M + 22, y + 5.5);
      y += 10;
    }
    y += 4;
  }

  // === BILLING CODES ===
  if (billingCodes.length > 0) {
    checkPage(30);
    doc.setFont('helvetica', 'bold'); doc.setFontSize(11); textC(doc, INK);
    doc.text('Billing Codes', M, y);
    fill(doc, INK); doc.rect(M, y + 2, 22, 0.8, 'F');
    y += 10;

    for (const b of billingCodes) {
      checkPage(8);
      doc.setFont('helvetica', 'bold'); doc.setFontSize(9); textC(doc, INK);
      doc.text(b.code, M + 4, y + 4);
      doc.setFont('helvetica', 'normal'); doc.setTextColor(59, 64, 61);
      doc.text(b.description, M + 30, y + 4);
      doc.setFontSize(7); textC(doc, GRAY);
      doc.text(b.code_type || '', M + CW - 22, y + 4);
      y += 7;
    }
    y += 6;
  }

  // === TRANSCRIPT ===
  if (data.segments.length > 0) {
    checkPage(20);
    doc.setFont('helvetica', 'bold'); doc.setFontSize(11); textC(doc, INK);
    doc.text('Consultation Transcript', M, y);
    fill(doc, INK); doc.rect(M, y + 2, 36, 0.8, 'F');
    y += 10;

    for (const seg of data.segments) {
      checkPage(12);
      doc.setFont('helvetica', 'bold'); doc.setFontSize(8);
      textC(doc, INK);
      doc.text((seg.speaker || 'Unknown').toUpperCase(), M + 4, y + 4);
      doc.setFont('helvetica', 'normal'); doc.setFontSize(8.5); doc.setTextColor(59, 64, 61);
      const tl = doc.splitTextToSize(seg.text, CW - 40);
      doc.text(tl, M + 30, y + 4);
      y += 4 + tl.length * 3.8;
    }
  }

  // === DISCLAIMER ===
  checkPage(18);
  y += 4;
  doc.setFillColor(244, 243, 239); doc.rect(M, y, CW, 12, 'F');
  doc.setDrawColor(19, 22, 20); doc.rect(M, y, CW, 12, 'S');
  doc.setFont('helvetica', 'bold'); doc.setFontSize(7); textC(doc, ACCENT);
  doc.text('CLINICAL REVIEW REQUIRED', M + 4, y + 5);
  doc.setFont('helvetica', 'normal'); doc.setFontSize(6.5); textC(doc, INK);
  doc.text('Generated by CURA agentic pipeline (openai/gpt-oss-120b Scribe, openai/gpt-oss-20b Auditor & Billing). Clinician verification is required before use.', M + 4, y + 9.5);

  // === FOOTER ===
  const pc = doc.getNumberOfPages();
  for (let p = 1; p <= pc; p++) {
    doc.setPage(p);
    fill(doc, DARK); doc.rect(0, 287, W, 10, 'F');
    doc.setFont('helvetica', 'normal'); doc.setFontSize(7); textC(doc, WHITE);
    doc.text('Generated by CURA Clinical Documentation System | Requires clinician review', M, 293);
    doc.text(`Page ${p} of ${pc}`, W - M, 293, { align: 'right' });
    fill(doc, INK); doc.rect(0, 287, W, 0.5, 'F');
  }

  // Unique filename: PatientID + Date + Time
  const ts = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
  doc.save(`Cura_Report_${data.patientId}_${ts}.pdf`);
}
