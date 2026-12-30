# Lab 4 task 1: Online Railway Reservation Activity Diagram

## Instructions

In this assignment, you will create an activity diagram that illustrates the process of online railway reservations. This diagram will help you visualize the interactions between different actors and the flow of activities involved in booking a train ticket.

Before you start drawing, identify the two main actors involved in the online railway reservation system, and represent the activities performed by the customer and the ticket counter.

Include key decision points:
- If the payment is successful, the system generates the ticket.
- If the payment fails, the customer can either retry the payment or cancel the booking.
- If the customer decides to cancel the ticket, the system processes the refund and moves to the final node.

After a successful booking, two activities occur simultaneously using a Fork/Join structure; both must complete before reaching the final node.
