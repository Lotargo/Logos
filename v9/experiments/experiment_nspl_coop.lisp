(require :asdf)

(defpackage :cognitive-engine (:use :cl))
(defvar cognitive-engine::*is-cli* t)
(load "v9/src/engine.lisp")
(load "v9/src/nspl.lisp")
(use-package :nspl)

(setf *random-state* (make-random-state t))

;; In-memory mock network pipe for LTP
(defvar *ltp-queue* nil)
(defvar *ltp-mutex* (sb-thread:make-mutex :name "ltp-mutex"))
(defvar *packets-lost* 0)
(defvar *node-b-cycles* 0)
(defvar *node-b-finished* nil)

(defun ltp-send (byte-vector)
  ;; Simulate 5% packet drop rate
  (if (< (random 1.0) 0.05)
      (progn
        (sb-thread:with-mutex (*ltp-mutex*)
          (incf *packets-lost*))
        (format t "[NETWORK] Packet dropped by simulated latency/loss layer.~%"))
      ;; Simulate network latency (50-150ms)
      (sb-thread:make-thread
       (lambda ()
         (sleep (+ 0.05 (random 0.1)))
         (sb-thread:with-mutex (*ltp-mutex*)
           (push byte-vector *ltp-queue*))))))

(defun ltp-receive ()
  (sb-thread:with-mutex (*ltp-mutex*)
    (if *ltp-queue*
        (pop *ltp-queue*)
        nil)))

;; --- Node A: The "Junior" Researcher ---
;; Broadcast a search candidate without assuming it passed the target.
(defun node-a-worker ()
  (format t "[Node A] Starting search for basic quantum subroutines...~%")
  (sleep 1)
  ;; Evolve Node A a simple quantum block
  (let* ((migration-pools (make-array 1 :initial-element nil))
         (migration-mutexes (map 'vector (lambda (x) (declare (ignore x)) (sb-thread:make-mutex)) (make-list 1)))
         (candidate (car (cognitive-engine::worker-loop '(seq q1 q2) :quantum 10 1 migration-pools migration-mutexes)))
         (packet (ast-to-nspl :quantum candidate))
         (bytes (serialize-nspl packet)))
    (format t "[Node A] Candidate: ~A~%" candidate)
    (loop repeat 10 while (not *node-b-finished*) do
      (format t "[Node A] Broadcasting candidate via NSPL to Swarm...~%")
      (ltp-send bytes)
      (sleep (max 0.2 (random 0.5))))))

;; --- Node B: The "Senior" Architect ---
;; Check the received prefix stream against the domain grammar.
(defun check-ast-prolog (proc-cell ast-str domain-id)
  (let* ((proc (car proc-cell))
         (query (format nil "nspl_invariants:verify_nspl_packet(~D, ~A, Penalty)." domain-id ast-str)))
    (handler-case
        (sb-ext:with-timeout 1.0
          (format (uiop:process-info-input proc) "~A~%" query)
          (force-output (uiop:process-info-input proc))
          (let ((response (read-line (uiop:process-info-output proc) nil :eof)))
            (if (and (stringp response) (not (eq response :eof)))
                (or (ignore-errors (read-from-string (string-trim '(#\Space #\Tab #\Return #\Newline #\") response)))
                    1000.0)
                1000.0)))
      (error () 1000.0))))

(defun node-b-worker ()
  ;; NSPL carries a flat gate stream. The v9 quantum target expects a
  ;; numeric matrix. A successful transfer alone cannot verify a circuit.
  (let* ((proc (uiop:launch-program (list "swipl" "-q" "-s" "v9/prolog/daemon.pl")
                                    :input :stream :output :stream))
         (cell (list proc)))
    (unwind-protect
         (loop repeat 80 do
           (incf *node-b-cycles*)
           (let ((bytes (ltp-receive)))
             (when bytes
               (let* ((packet (deserialize-nspl bytes))
                      (tokens (nspl-to-ast packet))
                      (payload (format nil "~([~{~A~^, ~}]~)" tokens))
                      (penalty (check-ast-prolog cell payload (nspl-packet-domain-id packet))))
                 (format t "[Node B] Packet ~A, format penalty ~A~%" tokens penalty)
                 (return (zerop penalty)))))
           (sleep 0.1))
      (setf *node-b-finished* t)
      (write-line "quit" (uiop:process-info-input proc))
      (force-output (uiop:process-info-input proc))
      (uiop:wait-process proc))))

(defun run-experiment ()
  (format t "===========================================================~%")
  (format t " EXPERIMENT 1: NSPL candidate transfer~%")
  (format t "===========================================================~%")
  (setf *ltp-queue* nil)
  (setf *packets-lost* 0 *node-b-cycles* 0 *node-b-finished* nil)
  (let ((start-time (get-internal-real-time)))
    (let ((thread-a (sb-thread:make-thread #'node-a-worker :name "Node-A"))
          (thread-b (sb-thread:make-thread #'node-b-worker :name "Node-B")))
      (sb-thread:join-thread thread-a)
      (let* ((accepted (sb-thread:join-thread thread-b))
             (end-time (get-internal-real-time))
             (time-sec (/ (- end-time start-time) internal-time-units-per-second)))
        (format t "===========================================================~%")
        (format t "METRICS_OUTPUT: packet_valid=~A polls=~D time_sec=~F lost_packets=~D~%"
                accepted *node-b-cycles* time-sec *packets-lost*)))))

(run-experiment)
