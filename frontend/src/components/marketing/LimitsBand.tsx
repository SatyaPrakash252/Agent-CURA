import React from 'react';

const LIMITS = [
  {
    title: 'Research prototype, not a medical device',
    body: 'Not clinically validated and not HIPAA, DPDP or GDPR compliant. Do not record real consultations or enter real patient identifiers.',
  },
  {
    title: 'Free-tier daily quotas and cold starts',
    body: 'Groq calls cap at 90 per day (~30 consultations) and Deepgram streams cap at 60 minutes per day. Render sleeps after 15 minutes idle, adding a 30 to 60 second cold start.',
  },
  {
    title: 'Bounded local code and drug tables',
    body: 'ICD-10-CM candidates validate against a 100-code subset, and drug safety checks inspect 12 interaction pairs and 10 dosage ranges rather than full RxNorm or SNOMED CT.',
  },
  {
    title: 'Clinician verification required',
    body: 'Every generated SOAP note, intent and billing code is a draft. The clinician owns the record and must inspect flagged safety items before acting.',
  },
];

export function LimitsBand() {
  return (
    <section
      id="limits"
      data-band="dark"
      aria-labelledby="heading-limits"
      className="w-full bg-ink text-paper px-page py-16 md:py-24 border-t border-b border-ink"
    >
      <div className="max-w-container mx-auto space-y-8">
        <h2 id="heading-limits" className="text-h1 text-paper">
          What CURA does not do
        </h2>

        <div className="grid grid-cols-1 md:grid-cols-2 border-t border-ink-70">
          {LIMITS.map((item) => (
            <div
              key={item.title}
              className="py-6 md:pr-8 border-b border-ink-70 space-y-2"
            >
              <h3 className="text-h3 text-paper">{item.title}</h3>
              <p className="font-serif text-body text-paper max-w-prose">
                {item.body}
              </p>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
