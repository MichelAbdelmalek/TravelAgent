# Recording a 2 to 3 minute demo

A plan takes about 8 to 15 minutes to build on a CPU model, so record in two parts and cut the waiting.

1. **Prepare.** `make up`, then open http://127.0.0.1:8080. Use made-up data only (never real names, dates of birth or passports).
2. **Part 1, the form (about 60 s).** Start the recording (macOS: Cmd+Shift+5, "Record selected portion"). Fill the six steps with this test case:
   - Traveller: any made-up name, Lebanese nationality, born 1990-03-14, passport expiry 2031-05-20.
   - Route: resident in Lebanon, Beirut (BEY) to Germany, cities Berlin and Munich, tourism.
   - Dates: 14 to 22 June 2027. Budget: USD 2,500 total (flights, accommodation, food, activities, local transport).
   - Diet: vegetarian. Interests: museums, history, beer gardens. Tick consent and the disclaimer, then submit.
3. **Wait.** Let the progress page run; stop the recording or cut this part in the editor.
4. **Part 2, the result (about 90 s).** Record the finished plan: Overview notices, Visa (deadlines and the checklist with sources), Flights (the labelled figure), Budget ("As planned" vs "Lean version"), Itinerary (evidence badges), Food.
5. **Say, or caption, three things:** nothing personal reaches the AI; every figure says whether it is official, estimated or AI-written; drafts are labelled as drafts.
6. Export as MP4, keep it under 100 MB, and link it from the README or the portfolio page (a `.mp4` in the repo is fine only if small; otherwise host it elsewhere).

# Publishing the Hugging Face demo Space

The folder `hf-space/` is a complete static Space (no code runs, no input, nothing stored). To publish it yourself:

```bash
pip install -U huggingface_hub
huggingface-cli login            # your own token; never commit it
huggingface-cli repo create travelagent-demo --type space --space_sdk static
cd hf-space && git init && git remote add space https://huggingface.co/spaces/<your-user>/travelagent-demo
git add . && git commit -m "TravelAgent demo" && git push space HEAD:main
```
