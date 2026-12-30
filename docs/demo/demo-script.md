# Optional narration for the three-minute demo

### 0:00–0:18

A repair company has ten appointments tomorrow, three technicians and four customers waiting for a slot. Which visits can go ahead? In RepairFlow, the dispatcher can check the schedule, see which customers still need to reply, and open the cases that need attention first.

### 0:18–0:49

I'll open a fictional appointment and simulate the customer answering. Pressing one expresses a preference to keep the visit. The agent still needs to check that somebody will be home. I'll confirm and describe a leaking washing machine near the metro. Here are the fields the agent collected and the steps that ran. I'm using local deterministic extraction. The browser also accepts typed replies, so this demonstration requires no telephone account.

### 0:49–1:07

Here are the technicians and their time slots. PostgreSQL checks that active visits for the same technician cannot overlap. If a customer cancels, the service can offer the opening to a waiting customer. The offer stays provisional until that customer accepts.

### 1:07–2:09

Let's test four decisions against the database. First, the customer wants a time when every eligible technician is busy. The system keeps the original booking and offers alternatives. We can expand the result to check the booking and the overlap count.

Next, the customer reports a burning smell. The conversation switches to safety guidance and opens an urgent human case. The original appointment is preserved.

Now the customer asks for a repair price. Our fictional service policy covers an inspection fee, but the actual repair depends on a diagnosis. The agent searches its documents and sends the question to a person without inventing a quote.

Finally, a customer asks us to stop calling. That changes their contact preference. Their scheduled visit remains intact.

### 2:09–2:22

Here are the cases that need a person. A coordinator can prioritize the urgent report, take ownership, record a note and resolve the case. They can reopen it if follow-up is needed.

### 2:22–2:40

I'll finish with the saved conversation. MongoDB keeps messages and execution steps. PostgreSQL holds the appointment and assignment. These local records let us review how a reply changed the schedule. The separate LangSmith submission links still require an authorized tracing account.

### 2:40–3:00

The SQL query groups tomorrow's ten appointments by technician in our business timezone. Here are the appointment columns. The MongoDB query filters conversations flagged for human review. In this saved example, repeated invalid input produced a case reference for the customer.
