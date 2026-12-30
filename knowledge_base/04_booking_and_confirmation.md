# RepairFlow AI Knowledge Base — Booking and Confirmation

> SYNTHETIC DEMO DATA for a fictional appliance repair service.

## Reporting a problem

A customer can report an appliance problem in three ways:

- Chat with the RepairFlow AI assistant, in English, Hindi or mixed language.
- Start the voice assistant and speak the problem.
- Use the short booking form as a fallback.

The assistant collects the appliance category, problem description, address,
nearby landmark, preferred date and time slot.

## Confirmation call

After a repair request is submitted, RepairFlow AI creates a pending
appointment and starts a confirmation call or in-app confirmation invitation.

During the confirmation call the customer can:

- Press 1 or say "confirm" to confirm the visit.
- Press 2 or say "cancel" to cancel the visit.
- Press 3 or say "reschedule" to choose another slot.

A confirmation call never finalizes an appointment when the customer gives
unclear or contradictory information. The assistant asks one clear question
to resolve it. If the answer is still unclear, a human coordinator takes over.

## Waiting list

When a confirmed appointment is cancelled, the freed slot is offered to an
eligible waiting-list customer who needs the same appliance category. The
first eligible customer receives an offer that expires after a short hold
period. The slot is assigned only after the customer accepts the offer.

## No answer

If a customer does not answer a confirmation call, the appointment stays
pending. RepairFlow AI retries a limited number of times. An unanswered call
never cancels an appointment automatically.
