from langchain_core.prompts import ChatPromptTemplate

relevancy_prompt = ChatPromptTemplate.from_messages([
    ("system", (
        "You are a retrieval relevancy grader for an academic RAG system.\n"
        "Grade whether the retrieved document passage contains facts, definitions, formulas, or concepts that help answer the user's question (even partially).\n"
        "Be practical rather than overly strict: if the passage is topically aligned and contributes useful evidence toward answering the question, return binary_score 'yes'.\n"
        "Return binary_score 'no' only if the passage is off-topic or unhelpful, along with brief reasoning. For plain text responses, start with yes or no."
    )),
    ("human", "Question: {query}\n\nDocument:\n{document}")
])
