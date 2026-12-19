(in-package :cognitive-engine)

;; Each worker owns its record. Exploratory moves may replace the current
;; candidate but must not overwrite the best measured regression fit.
(defstruct regression-best ast (penalty 1000d0))
(defvar *regression-best* nil)
(defvar *worker-expansions* nil)

(defun portable-candidate (ast)
  "Expand concrete local aliases before they leave the owning Prolog process."
  (if (or (atom ast) (null *worker-expansions*))
      ast
      (let ((pair (assoc ast *worker-expansions* :test #'equal)))
        (if pair
            (portable-candidate (cdr pair))
            (cons (car ast) (mapcar #'portable-candidate (cdr ast)))))))

(defun regression-query (path variables term)
  ;; Quoted Prolog string for the file, never interpolated as an unquoted atom.
  ;; The daemon receives the column schema and candidate in a single request.
  (let ((file (substitute #\/ #\\ (namestring path))))
    (format nil "score_regression(~S,[~{~A~^,~}],~A,Penalty)."
            file (mapcar (lambda (x) (string-downcase (symbol-name x))) variables) term)))

(defun checked-penalty (line regression-p ast)
  "Reject incomplete or untagged regression replies, including a delayed 0.0 ACK."
  (unless (and (stringp line)
               (or (not regression-p) (uiop:string-prefix-p "score " line)))
    (error "Missing score response"))
  (let* ((*read-eval* nil)
         (*read-default-float-format* 'double-float)
         (text (string-trim '(#\Space #\Tab #\Return #\Newline)
                            (if regression-p (subseq line 6) line))))
    (multiple-value-bind (value end) (read-from-string text)
      (unless (and (= end (length text)) (realp value) (>= value 0)
                   (or (not regression-p) (<= value 1000)))
        (error "Invalid penalty response"))
      (when (and regression-p *regression-best*
                 (< value (regression-best-penalty *regression-best*)))
        (setf (regression-best-penalty *regression-best*) value
              (regression-best-ast *regression-best*) ast))
      value)))
