# RepairFlow AI Knowledge Base — Policies and Working Hours

> SYNTHETIC DEMO DATA for a fictional appliance repair service.

## Working hours

- Service visits run Monday to Sunday, 09:00 to 18:00 India Standard Time.
- Appointment slots are one hour long: 09:00-10:00 through 17:00-18:00.
- The last appointment slot of the day starts at 17:00.

## Appointment duration

A standard diagnosis and repair visit is booked for a one-hour slot.
The technician contacts the customer if a repair needs a longer window.

## Cancellation policy

- A customer can cancel a confirmed appointment at no charge before the
  technician starts travel.
- Cancelling frees the slot for waiting-list customers.
- A customer can cancel from the app, during a confirmation call, or by
  telling the AI assistant.

## Rescheduling policy

- A customer can reschedule to any free one-hour slot within working hours.
- The assistant offers alternative slots when the first choice is full.
- Rescheduling keeps the same repair request and booking history.

## Technician visit process

1. A customer reports a problem through chat, voice or the booking form.
2. RepairFlow AI creates a pending appointment and sends a confirmation call
   or an in-app confirmation invitation.
3. After the customer confirms, the scheduling engine assigns a qualified
   technician.
4. The technician receives the assignment, acknowledges it and updates job
   status: on the way, arrived, in progress, completed.
5. The customer sees each status change in the repair tracking timeline.
6. After completion the customer can submit feedback.

## Technician acknowledgement

A technician must acknowledge a new assignment before the visit. If a
technician does not answer, the coordinator reassigns the job.

## Contact and escalation policy

- Urgent safety hazards are escalated to a human coordinator immediately.
- Questions outside verified knowledge are escalated to a human coordinator.
- A human coordinator can be reached through the app escalation queue.
- A customer can ask not to receive automated calls. That preference is
  recorded and automated confirmation calls stop. The appointment itself is
  not cancelled unless the customer explicitly cancels it.
