(in-package :cognitive-engine)

;; Bind once per worker and again in the parent for final scoring and hybrids.
;; The serialized goal is isolated from later mutations and ADF registration.
(defvar *unified-goal* nil)
(defvar *unified-best* nil)
(defstruct task-best ast (penalty 1000d0))

(defun task-query (term)
  (format nil "score_unified(~A,~A,Penalty)." *unified-goal* term))

(defun task-response (line ast)
  ;; Never let a delayed acknowledgement of a rule update count as a score.
  (unless (and (stringp line) (uiop:string-prefix-p "task " line))
    (error "Missing task score"))
  (let ((*read-eval* nil)
        (*read-default-float-format* 'double-float))
    (multiple-value-bind (n end) (read-from-string line t nil :start 5)
      (unless (and (= end (length line)) (realp n) (<= 0 n 1000))
        (error "Invalid task score"))
      (when (and *unified-best* (< n (task-best-penalty *unified-best*)))
        (setf (task-best-penalty *unified-best*) n
              (task-best-ast *unified-best*) (copy-tree ast)))
      n)))

(defun verified-winners (results domain daemon)
  "Keep partial candidates available for diagnostics, outside the winner list."
  (let ((candidates (remove-duplicates (remove nil (mapcar #'car results)) :test #'equal)))
    (if (or (not (eq domain :unified)) (null candidates))
        candidates
        (let ((cell (list (uiop:launch-program (list "swipl" "-q" "-s" daemon)
                                              :input :stream :output :stream))))
          (unwind-protect
               (remove-if-not (lambda (ast)
                                (zerop (check-with-prolog ast :unified cell :target)))
                              candidates)
            (let ((active (car cell)))
              (write-line "quit" (uiop:process-info-input active))
              (finish-output (uiop:process-info-input active))
              (uiop:wait-process active)))))))
