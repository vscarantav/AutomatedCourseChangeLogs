"""Desktop review window. Closing it needs no cleanup of pending decisions."""

from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import ttk

from course_links import (
    approve_link, canvas_code, course_id_from_link, course_url, find_candidates, get_course, lookup_code,
    pending_issue, read_catalog, read_queue, replacement_error,
)


class ReviewWindow:
    def __init__(self, window, root, reviews):
        self.window = window
        self.root = root
        self.reviews = iter(reviews)
        window.title("Review Canvas course links")
        window.minsize(610, 250)
        self.frame = ttk.Frame(window, padding=18)
        self.frame.pack(fill="both", expand=True)
        self.status = tk.StringVar(window)
        ttk.Label(window, textvariable=self.status, wraplength=590,
                  padding=(18, 4)).pack(fill="x")
        self.next_course()

    def clear(self):
        for child in self.frame.winfo_children():
            child.destroy()
        self.status.set("")
        self.label(f"{self.row['course_code']} · {self.row['language']}")
        self.label(f"Reason for review: {self.issue['reason']}")

    def label(self, text):
        ttk.Label(self.frame, text=text, wraplength=590).pack(anchor="w", pady=3)

    def button(self, parent, text, command):
        ttk.Button(parent, text=text, command=command).pack(side="left", padx=(0, 6))

    def next_course(self):
        review = next(self.reviews, None)
        if review is None:
            self.window.destroy()
            return
        self.row, self.issue = review
        self.clear()
        self.lookup(lambda: find_candidates(self.row, self.issue), self.show_candidates,
                    lambda error: self.manual(f"Canvas search failed. {error}"))

    def lookup(self, operation, success, failure):
        # Keep the close button responsive even while a Canvas request times out.
        results = Queue()

        def work():
            try:
                results.put((True, operation()))
            except Exception as exc:
                results.put((False, str(exc)))

        def poll():
            try:
                ok, value = results.get_nowait()
            except Empty:
                self.window.after(75, poll)
                return
            (success if ok else failure)(value)

        self.status.set("Checking Canvas…")
        Thread(target=work, daemon=True).start()
        self.window.after(75, poll)

    def show_candidates(self, courses, *, manual=False):
        self.clear()
        if not courses:
            self.manual("Canvas found no eligible master.")
            return
        self.label("Is this the correct replacement?")
        choices = [f"{course['name']}  ·  {course['id']}" for course in courses]
        selection = ttk.Combobox(self.frame, values=choices, state="readonly", width=76)
        selection.pack(fill="x", pady=4)
        selection.current(0)
        detail = tk.StringVar(self.window)
        link = tk.StringVar(self.window)

        def select(event=None):
            course = courses[selection.current()]
            identifier = canvas_code(course)
            if manual and identifier.casefold() != lookup_code(self.row).casefold():
                detail.set(f"Course code will change from {lookup_code(self.row)} to {identifier}  ·  {self.row['language']}")
            else:
                detail.set(f"{identifier}  ·  {self.row['language']}")
            link.set(course_url(course))
            self.status.set("")

        select()
        selection.bind("<<ComboboxSelected>>", select)
        ttk.Label(self.frame, textvariable=detail).pack(anchor="w")
        ttk.Entry(self.frame, textvariable=link, state="readonly").pack(fill="x", pady=6)

        def copy():
            self.window.clipboard_clear()
            self.window.clipboard_append(link.get())
            self.status.set("Copied.")

        def confirm():
            url = link.get()
            self.clear()
            self.lookup(lambda: approve_link(self.root, self.row, url, manual=manual),
                        lambda _: self.next_course(), self.manual)

        actions = ttk.Frame(self.frame)
        actions.pack(anchor="w", pady=6)
        self.button(actions, "Copy URL", copy)
        self.button(actions, "Yes", confirm)
        self.button(actions, "No", self.manual)
        self.button(actions, "Review later", self.next_course)

    def manual(self, message="", initial=""):
        self.clear()
        self.label("Paste the correct Canvas course URL")
        entry = ttk.Entry(self.frame, width=76)
        entry.pack(fill="x", pady=6)
        entry.insert(0, initial)
        entry.focus_set()

        def check(event=None):
            url = entry.get().strip()
            self.clear()

            def validate():
                course = get_course(course_id_from_link(url))
                error = replacement_error(self.row, course, manual=True)
                if error:
                    raise ValueError(error)
                return [course]

            self.lookup(validate, lambda courses: self.show_candidates(courses, manual=True),
                        lambda error: self.manual(error, url))

        entry.bind("<Return>", check)
        actions = ttk.Frame(self.frame)
        actions.pack(anchor="w")
        self.button(actions, "Check URL", check)
        self.button(actions, "Review later", self.next_course)
        self.status.set(message)


def review_pending(root, rows=None):
    queue = read_queue(root)
    if rows is None:
        rows = read_catalog(root)["courses"]
    reviews = [(row, pending_issue(queue, row)) for row in rows]
    reviews = [review for review in reviews if review[1]]
    reviews.sort(key=lambda review: not review[0].get("course_url"))
    if not reviews:
        print("No Canvas course links need review.")
        return
    window = tk.Tk()
    ReviewWindow(window, root, reviews)
    window.mainloop()
