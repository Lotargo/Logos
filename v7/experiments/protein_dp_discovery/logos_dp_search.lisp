;;;; logos_dp_search.lisp
;;;; Pure Common Lisp (SBCL) + SWI-Prolog (dp_axioms.pl) + SM75 CUDA (dp_gpu_eval.dll)
;;;; Anti-Tomato Protein Sequence DP Discovery Experiment
;;;;
;;;; ZERO Smith-Waterman scores in training objective (binary homology labels only!).
;;;; ZERO SW templates. Identical mutation/crossover ops across ablation arms.

(require :asdf)
(require :uiop)

(defpackage :logos-dp
  (:use :cl :sb-alien))
(in-package :logos-dp)

;;; =========================================================================
;;; 1. Native SM75 CUDA DLL Bindings via SBCL sb-alien (zero Quicklisp needed)
;;; =========================================================================

(defvar *base-dir*
  (make-pathname :name nil :type nil :defaults *load-truename*))

(load-shared-object (namestring (merge-pathnames "dp_gpu_eval.dll" *base-dir*)))

(define-alien-routine ("dp_gpu_load_dataset" %dp-load-dataset) int
  (path c-string))

(define-alien-routine ("dp_gpu_eval_batch" %dp-eval-batch) int
  (slot-id int)
  (ops-all (* int))
  (args-all (* int))
  (offs (* int))
  (lens (* int))
  (readouts (* int))
  (n-asts int)
  (pair-limit int)
  (out-aucs (* single-float))
  (out-margins (* single-float)))

;;; Opcodes matching dp_gpu_eval.cu
(defparameter *op-codes*
  '((add . 1) (sub . 2) (mul . 3) (min . 4) (max . 5) (if_eq . 6) (neg . 7)
    (diag . 8) (up . 9) (left . 10) (diag2 . 11) (i_pos . 12) (j_pos . 13) (eq . 14)))

(defparameter *readout-codes*
  '((grid_max . 0) (bottom_right . 1) (grid_sum . 2)))

(defparameter *readouts* '(grid_max bottom_right grid_sum))
(defparameter *bin-ops* '(add sub mul min max if_eq))
(defparameter *sym-bin-ops* '(add mul min max))
(defparameter *leaves* '(diag up left diag2 i_pos j_pos eq))
(defparameter *consts* '(-4 -3 -2 -1 0 1 2 3 4))

;;; =========================================================================
;;; 2. Deterministic PRNG & AST Utilities
;;; =========================================================================

(defvar *rng-state* 42)

(defun seed-rng (s)
  (setf *rng-state* (logand (max 1 s) #x7fffffff)))

(defun rng-next ()
  ;; Park-Miller LCG (deterministic across runs)
  (setf *rng-state* (mod (* *rng-state* 48271) 2147483647))
  *rng-state*)

(defun rng-int (n)
  (mod (rng-next) n))

(defun rng-float ()
  (/ (float (rng-next) 1.0d0) 2147483647.0d0))

(defun pick (lst)
  (nth (rng-int (length lst)) lst))

(defun ast-size (expr)
  (cond ((atom expr) 1)
        (t (1+ (reduce #'+ (cdr expr) :key #'ast-size)))))

(defun ast-depth (expr)
  (cond ((atom expr) 0)
        (t (1+ (reduce #'max (cdr expr) :key #'ast-depth :initial-value 0)))))

(defun swap-seq (expr)
  "Swap sequence A <-> B: up <-> left, i_pos <-> j_pos."
  (cond
    ((eq expr 'up) 'left)
    ((eq expr 'left) 'up)
    ((eq expr 'i_pos) 'j_pos)
    ((eq expr 'j_pos) 'i_pos)
    ((atom expr) expr)
    (t (cons (car expr) (mapcar #'swap-seq (cdr expr))))))

(defun random-leaf ()
  (if (< (rng-int 100) 58)
      (pick *leaves*)
      (pick *consts*)))

(defun random-expr (max-depth)
  (if (or (<= max-depth 0) (< (rng-int 100) 28))
      (random-leaf)
      (let ((r (rng-int 100)))
        (cond
          ((< r 8)
           (list 'neg (random-expr (1- max-depth))))
          ((< r 36)
           ;; Generic symmetric binary constructor: (sym-op X (swap X))
           (let ((sub (random-expr (1- max-depth))))
             (list (pick *sym-bin-ops*) sub (swap-seq sub))))
          (t
           (list (pick *bin-ops*)
                 (random-expr (1- max-depth))
                 (random-expr (1- max-depth))))))))

(defun random-prog ()
  (cons (pick *readouts*) (random-expr (+ 1 (rng-int 4)))))

;;; Collect all subtrees & path-based replacement
(defun collect-subtrees (expr)
  (if (atom expr)
      (list expr)
      (cons expr (mapcan #'collect-subtrees (cdr expr)))))

(defun replace-random-node (expr fn)
  (let* ((sz (ast-size expr))
         (target (rng-int sz))
         (idx 0))
    (labels ((walk (e)
               (let ((cur idx))
                 (incf idx)
                 (if (= cur target)
                     (funcall fn e)
                     (if (atom e)
                         e
                         (cons (car e) (mapcar #'walk (cdr e))))))))
      (walk expr))))

(defun mutate-node (node)
  (let ((r (rng-int 100)))
    (cond
      ((integerp node)
       (cond ((< r 55) (max -4 (min 4 (+ node (if (zerop (rng-int 2)) 1 -1)))))
             ((< r 80) (random-leaf))
             (t (random-expr 1))))
      ((symbolp node)
       (cond ((< r 50) (random-leaf))
             ((< r 78) (random-expr 1))
             (t (let ((sub (random-expr 1)))
                  (list (pick *sym-bin-ops*) sub (swap-seq sub))))))
      ((and (consp node) (= (length node) 2))
       (if (< r 50) (second node) (random-expr 1)))
      ((and (consp node) (= (length node) 3))
       (cond
         ((< r 32) (list (pick *bin-ops*) (second node) (third node)))
         ((< r 52) (if (zerop (rng-int 2)) (second node) (third node)))
         ((< r 72) (list (pick *bin-ops*) node (random-expr 1)))
         ((< r 88)
          ;; Generic symmetric wrap (sym-op X (swap X))
          (let ((sub (if (zerop (rng-int 2)) node (random-expr 1))))
            (list (pick *sym-bin-ops*) sub (swap-seq sub))))
         (t (random-expr 2))))
      (t (random-expr 1)))))

(defun mutate-expr (expr)
  (let ((r (rng-int 100)))
    (cond
      ((< r 14)
       ;; Symmetrize entire expression via generic AC op
       (let ((sub (if (and (consp expr) (> (ast-size expr) 10))
                      (pick (cdr expr))
                      expr)))
         (list (pick *sym-bin-ops*) sub (swap-seq sub))))
      ((< r 26)
       ;; Wrap root with binary op + constant/leaf/sym-pair
       (if (zerop (rng-int 2))
           (list (pick *bin-ops*) (random-leaf) expr)
           (let ((s (random-expr 1)))
             (list (pick *sym-bin-ops*) expr (list (pick *sym-bin-ops*) s (swap-seq s))))))
      (t
       (let ((m (replace-random-node expr #'mutate-node)))
         ;; If mutation touched one side of an up/left pair, 40% chance to mirror symmetrically
         (if (and (< (rng-int 100) 40) (not (equal m (swap-seq m))) (<= (ast-size m) 14))
             (list (pick *sym-bin-ops*) m (swap-seq m))
             m))))))

(defun crossover-expr (e1 e2)
  (let* ((subs (collect-subtrees e2))
         (donor (pick subs)))
    (replace-random-node e1 (lambda (old) (declare (ignore old)) donor))))

(defun mutate-prog (prog)
  (let ((ro (car prog))
        (ex (cdr prog)))
    (if (< (rng-int 100) 12)
        (cons (pick *readouts*) ex)
        (cons ro (mutate-expr ex)))))

(defun crossover-prog (p1 p2)
  (cons (if (zerop (rng-int 2)) (car p1) (car p2))
        (crossover-expr (cdr p1) (cdr p2))))

;;; =========================================================================
;;; 3. SWI-Prolog Universal Axiom Daemon Interface
;;; =========================================================================

(defun expr-to-prolog (expr)
  (cond
    ((integerp expr) (format nil "~D" expr))
    ((symbolp expr) (string-downcase (symbol-name expr)))
    ((consp expr)
     (format nil "~A(~{~A~^, ~})"
             (string-downcase (symbol-name (car expr)))
             (mapcar #'expr-to-prolog (cdr expr))))))

(defun prog-to-prolog (prog)
  (format nil "dp_censor(prog(~A, ~A), Status)."
          (string-downcase (symbol-name (car prog)))
          (expr-to-prolog (cdr prog))))

(defun resolve-swipl ()
  (or (and (probe-file "C:/Program Files/swipl/bin/swipl.exe")
           "C:/Program Files/swipl/bin/swipl.exe")
      "swipl"))

(defun launch-prolog-daemon ()
  (uiop:launch-program
   (list (resolve-swipl) "-q" "-s" (namestring (merge-pathnames "dp_axioms.pl" *base-dir*)) "-g" "daemon")
   :input :stream
   :output :stream))

(defun stop-prolog-daemon (proc)
  (ignore-errors
    (write-line "quit" (uiop:process-info-input proc))
    (force-output (uiop:process-info-input proc))
    (uiop:wait-process proc)))

(defun check-prolog-axioms (proc prog)
  (let ((q (prog-to-prolog prog)))
    (write-line q (uiop:process-info-input proc))
    (force-output (uiop:process-info-input proc))
    (let ((line (read-line (uiop:process-info-output proc) nil "REJECT")))
      (and (stringp line) (>= (length line) 6) (string= (subseq line 0 6) "ACCEPT")))))

;;; =========================================================================
;;; 4. RPN Flattening & Batched SM75 GPU Evaluation
;;; =========================================================================

(defun flatten-rpn (expr)
  (let ((ops nil) (args nil))
    (labels ((walk (e)
               (cond
                 ((integerp e)
                  (push 15 ops) (push e args))
                 ((symbolp e)
                  (let ((c (cdr (assoc e *op-codes*))))
                    (push c ops) (push 0 args)))
                 ((consp e)
                  (dolist (ch (cdr e)) (walk ch))
                  (let ((c (cdr (assoc (car e) *op-codes*))))
                    (push c ops) (push 0 args))))))
      (walk expr)
      (values (nreverse ops) (nreverse args)))))

(defun eval-batch-gpu (slot-id progs pair-limit)
  (let* ((n (length progs))
         (flat-ops nil)
         (flat-args nil)
         (offs (make-array n :element-type '(signed-byte 32)))
         (lens (make-array n :element-type '(signed-byte 32)))
         (ros  (make-array n :element-type '(signed-byte 32)))
         (pos 0))
    (loop for p in progs for k from 0 do
      (multiple-value-bind (ops args) (flatten-rpn (cdr p))
        (setf (aref offs k) pos)
        (setf (aref lens k) (length ops))
        (setf (aref ros k) (cdr (assoc (car p) *readout-codes*)))
        (dolist (o ops) (push o flat-ops))
        (dolist (a args) (push a flat-args))
        (incf pos (length ops))))
    (setf flat-ops (nreverse flat-ops)
          flat-args (nreverse flat-args))
    (let ((total-nodes pos))
      (with-alien ((c-ops (array int 16384))
                   (c-args (array int 16384))
                   (c-offs (array int 1024))
                   (c-lens (array int 1024))
                   (c-ros  (array int 1024))
                   (c-aucs (array single-float 1024))
                   (c-margs (array single-float 1024)))
        (loop for o in flat-ops for i from 0 do (setf (deref c-ops i) o))
        (loop for a in flat-args for i from 0 do (setf (deref c-args i) a))
        (dotimes (k n)
          (setf (deref c-offs k) (aref offs k))
          (setf (deref c-lens k) (aref lens k))
          (setf (deref c-ros k)  (aref ros k)))
        (let ((rc (%dp-eval-batch slot-id
                                  (cast c-ops (* int))
                                  (cast c-args (* int))
                                  (cast c-offs (* int))
                                  (cast c-lens (* int))
                                  (cast c-ros (* int))
                                  n pair-limit
                                  (cast c-aucs (* single-float))
                                  (cast c-margs (* single-float)))))
          (assert (= rc 0) () "GPU eval failed with rc=~D" rc)
          (loop for k below n
                collect (cons (deref c-aucs k) (deref c-margs k))))))))

(defun score-candidate (prog auc margin)
  ;; ZERO SW scores! Pure binary homology AUC + tiny tie-break margin + Occam bloat penalty.
  ;; Margin weight 0.02 cannot outweigh even a single AUC rank swap (~0.156), preventing cap-hacking.
  (+ (* 1000.0 (- 1.0 auc))
     (* -0.02 margin)
     (* 0.03 (ast-size (cdr prog)))))

;;; =========================================================================
;;; 5. Fair 3-Arm Ablation Runner (Exact Same GPU Budget, Fixed Seed)
;;; =========================================================================

(defstruct cand prog score auc margin)

(defun prog-key (prog)
  (format nil "~A:~A" (car prog) (expr-to-prolog (cdr prog))))

(defun run-arm (arm-name slot-id prolog-proc &key (use-prolog nil) (use-evo t) (gpu-budget 8192) (batch-size 256) (seed 42))
  (seed-rng seed)
  (let* ((t0 (get-internal-real-time))
         (seen (make-hash-table :test #'equal))
         (elites nil)
         (gpu-evals 0)
         (prolog-checked 0)
         (prolog-accepted 0)
         (best (make-cand :prog nil :score 1e9 :auc 0.0 :margin -10.0))
         (gen 0))
    (flet ((propose-one ()
             (if (or (not use-evo) (null elites) (< (rng-int 100) 15))
                 (random-prog)
                 (let ((r (rng-int 100)))
                   (cond
                     ((< r 72)
                      (mutate-prog (cand-prog (pick elites))))
                     (t
                      (crossover-prog (cand-prog (pick elites))
                                      (cand-prog (pick elites)))))))))
      (loop while (< gpu-evals gpu-budget) do
        (incf gen)
        (let ((batch nil)
              (attempts 0)
              (target-b (min batch-size (- gpu-budget gpu-evals))))
          (loop while (and (< (length batch) target-b) (< attempts (* target-b 80))) do
            (incf attempts)
            (let* ((p (propose-one))
                   (sz (ast-size (cdr p))))
              (when (and (<= 2 sz 25) (<= (ast-depth (cdr p)) 6))
                (let ((key (prog-key p)))
                  (unless (gethash key seen)
                    (setf (gethash key seen) t)
                    (if use-prolog
                        (progn
                          (incf prolog-checked)
                          (when (check-prolog-axioms prolog-proc p)
                            (incf prolog-accepted)
                            (push p batch)))
                        (push p batch)))))))
          (when (null batch) (return))
          (setf batch (nreverse batch))

          ;; Two-stage GPU pre-filter: Stage 1 (48 balanced pairs) -> Stage 2 (all 160 pairs on top 32)
          (let* ((pre-res (eval-batch-gpu slot-id batch 48))
                 (pre-cands (loop for p in batch for (auc . m) in pre-res
                                  collect (make-cand :prog p :score (score-candidate p auc m) :auc auc :margin m))))
            (incf gpu-evals (length batch))
            (setf pre-cands (sort pre-cands #'< :key #'cand-score))
            (let* ((survivors (subseq pre-cands 0 (min 32 (length pre-cands))))
                   (surv-progs (mapcar #'cand-prog survivors))
                   (full-res (eval-batch-gpu slot-id surv-progs 0))
                   (full-cands (loop for p in surv-progs for (auc . m) in full-res
                                     collect (make-cand :prog p :score (score-candidate p auc m) :auc auc :margin m))))
              (dolist (c full-cands)
                (when (< (cand-score c) (cand-score best))
                  (setf best c)
                  (format t "  [~A gen ~2D evals ~5D] NEW BEST: score=~,3F AUC=~,4F margin=~,2F sz=~D | ~A ~A~%"
                          arm-name gen gpu-evals (cand-score c) (cand-auc c) (cand-margin c)
                          (ast-size (cdr (cand-prog c))) (car (cand-prog c)) (expr-to-prolog (cdr (cand-prog c))))))
              ;; Update elite pool (top 24 diverse candidates)
              (let ((merged (sort (append elites full-cands) #'< :key #'cand-score))
                    (next-elites nil)
                    (ekeys (make-hash-table :test #'equal)))
                (dolist (c merged)
                  (let ((k (prog-key (cand-prog c))))
                    (unless (gethash k ekeys)
                      (setf (gethash k ekeys) t)
                      (push c next-elites)
                      (when (>= (length next-elites) 24) (return)))))
                (setf elites (nreverse next-elites))))))))
    (let ((elapsed (/ (- (get-internal-real-time) t0) (coerce internal-time-units-per-second 'double-float))))
      (format t "=== ARM ~A DONE in ~,2Fs | gpu_evals=~D | prolog=~D/~D (~,1F% pass) | BEST: AUC=~,4F margin=~,2F ===~%"
              arm-name elapsed gpu-evals prolog-accepted prolog-checked
              (if (> prolog-checked 0) (* 100.0 (/ prolog-accepted (float prolog-checked))) 0.0)
              (cand-auc best) (cand-margin best))
      (list :arm arm-name
            :elapsed elapsed
            :gpu-evals gpu-evals
            :prolog-checked prolog-checked
            :prolog-accepted prolog-accepted
            :readout (string-downcase (symbol-name (car (cand-prog best))))
            :expr-prolog (expr-to-prolog (cdr (cand-prog best)))
            :expr-lisp (format nil "~S" (cdr (cand-prog best)))
            :size (ast-size (cdr (cand-prog best)))
            :train-auc (cand-auc best)
            :train-margin (cand-margin best)
            :train-score (cand-score best)))))

;;; =========================================================================
;;; 6. Run Experiment & Save JSON
;;; =========================================================================

(defun json-escape (s)
  (with-output-to-string (out)
    (loop for ch across s do
      (cond ((char= ch #\") (write-string "\\\"" out))
            ((char= ch #\\) (write-string "\\\\" out))
            ((char= ch #\Newline) (write-string " " out))
            ((char= ch #\Return) nil)
            (t (write-char ch out))))))

(defun write-results-json (path arms)
  (with-open-file (s path :direction :output :if-exists :supersede)
    (format s "[~%")
    (loop for a in arms for i from 0 do
      (format s "  {\"arm\": \"~A\", \"elapsed_s\": ~,3F, \"gpu_evals\": ~D, \"prolog_checked\": ~D, \"prolog_accepted\": ~D, \"readout\": \"~A\", \"expr_prolog\": \"~A\", \"expr_lisp\": \"~A\", \"size\": ~D, \"train_auc\": ~,6F, \"train_margin\": ~,4F, \"train_score\": ~,4F}~A~%"
              (getf a :arm) (getf a :elapsed) (getf a :gpu-evals)
              (getf a :prolog-checked) (getf a :prolog-accepted)
              (getf a :readout) (json-escape (getf a :expr-prolog)) (json-escape (getf a :expr-lisp))
              (getf a :size) (getf a :train-auc) (getf a :train-margin) (getf a :train-score)
              (if (< i (1- (length arms))) "," "")))
    (format s "]~%")))

(defun main ()
  (let* ((argv (cdr sb-ext:*posix-argv*))
         (seed (if (first argv) (parse-integer (first argv)) 42))
         (out-name (if (second argv) (second argv) "results_discovery.json"))
         (mode (if (third argv) (third argv) "main"))
         (train-path (namestring (merge-pathnames "data/train.bin" *base-dir*)))
         (slot (%dp-load-dataset train-path))
         (prolog (launch-prolog-daemon)))
    (assert (>= slot 0) () "Failed to load train dataset: ~A (rc=~D)" train-path slot)
    (unwind-protect
         (if (string= mode "extra")
             (progn
               (format t "Loaded train dataset (slot ~D). Running extra reviewer controls (random_with_prolog@32k + evo_no_prolog@65k, seed=~D)...~%~%" slot seed)
               (let* ((r4 (run-arm "random_with_prolog" slot prolog :use-prolog t   :use-evo nil :gpu-budget 32768 :seed seed))
                      (r5 (run-arm "evo_no_prolog_65k"  slot prolog :use-prolog nil :use-evo t   :gpu-budget 65536 :seed seed)))
                 (write-results-json (namestring (merge-pathnames out-name *base-dir*))
                                     (list r4 r5))))
             (progn
               (format t "Loaded train dataset (slot ~D). Starting fair 3-arm ablation (budget=32768 GPU evals, seed=~D)...~%~%" slot seed)
               (let* ((r1 (run-arm "random_no_prolog" slot prolog :use-prolog nil :use-evo nil :gpu-budget 32768 :seed seed))
                      (r2 (run-arm "evo_no_prolog"    slot prolog :use-prolog nil :use-evo t   :gpu-budget 32768 :seed seed))
                      (r3 (run-arm "logos_full"       slot prolog :use-prolog t   :use-evo t   :gpu-budget 32768 :seed seed)))
                 (write-results-json (namestring (merge-pathnames out-name *base-dir*))
                                     (list r1 r2 r3)))))
      (stop-prolog-daemon prolog))))

(main)
