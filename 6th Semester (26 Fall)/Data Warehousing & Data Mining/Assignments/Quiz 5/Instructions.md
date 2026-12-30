# Quiz 5: Apriori on your own baskets

- **Course:** CSC-315 Data Warehousing and Data Mining · Fall 2026 · UIT University
- **Module:** Week 14 (Data Warehouse)
- **Due Date:** December 24, 2026 3:35 PM
- **Time:** 30 minutes · **Total marks:** 10 · `min_sup = 3 baskets` · `min_conf = 80%`

## Instructions
1. Write your **name, and roll number** at the top of your answer sheet.
2. Everyone uses the **same 10 baskets, T0 to T9**, shown below.
3. **Cross out the basket whose number is the last digit of your roll number.** Example: 24SP-047-SE crosses out **T7**. Work on the remaining **9 baskets only**. An answer worked on the wrong baskets gets zero.
4. Items are letters: **A** Bread, **B** Milk, **C** Eggs, **D** Tea, **E** Sugar, **F** Butter.
5. Show every count. Every answer needs **a reason**; an answer without a reason gets half marks.
6. Use of any Generative AI Tool is strictly not allowed. Such answers will be cancelled.

## The baskets

| Basket | Items | Basket | Items |
| :--- | :--- | :--- | :--- |
| T0 | A, C, F | T5 | A, C, D, F |
| T1 | A, B, C, D | T6 | A, C, D |
| T2 | A, B, C, E | T7 | A, B, C, D |
| T3 | B, D | T8 | B, C, E |
| T4 | A, C, F | T9 | A, B, D, F |

## Questions

### A. Pass 1: single items (1.5 marks)
1. Count each item A to F in your 9 baskets (table C1).
2. Write L1. Which item is removed, and why?

### B. Pass 2: pairs (2.5 marks)
1. Write every pair C2 that can be made from L1, with its count. -- Union
2. Write L2. Why are the other pairs removed?

### C. Pass 3: triples (2.5 marks)
1. Join: make C3 by joining pairs in L2 that share their first item.
2. Prune: remove every triple that has a pair not in L2. For each, name that pair.
3. Count the triples that remain and write L3.

### D. Pass 4: groups of four (1.5 marks)
1. Join: make C4 by joining triples in L3 that share their first two items.
2. Is any C4 candidate frequent? Why does Apriori stop here?

### E. Rule (2 marks)
Write your L3 itemsets in alphabetical order.
- **Male students:** take the **first** itemset `{X, Y, Z}` and use the rule `{X, Y} -> Z`.
- **Female students:** take the **last** itemset `{X, Y, Z}` and use the rule `{Y, Z} -> X`.

1. Find the **support** of your right-hand item Z as a fraction of your 9 baskets. Show the count. You will need it for lift.
2. Find the **confidence** of your rule. Show the formula and the counts. Is your rule strong? Compare its confidence with `min_conf`.
3. Find the **lift** of your rule. Is the rule useful? Give a reason from the lift value.
