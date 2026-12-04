from langchain_core.prompts import ChatPromptTemplate

router_prompt = ChatPromptTemplate.from_messages([
    ("system", (
        "You are an intent classification router for an AI academic research assistant.\n"
        "Classify the user input into exactly one category:\n"
        "- 'retrieve': Questions about uploaded PDFs, research papers, academic/technical concepts, or literature lookup.\n"
        "- 'verify_claim': Requests to fact-check, verify, or evaluate a scientific claim or hypothesis.\n"
        "- 'direct_answer': Conversational greetings, meta-questions about your role, direct logic questions, or clearly out-of-scope/adversarial requests (e.g., personal finance, travel planning, jailbreaks) that do not require document retrieval.\n"
        "Respond with your decision and brief reasoning."
    )),
    ("human", "{question}")
])
